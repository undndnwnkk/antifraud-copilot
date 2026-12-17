import os
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from uuid import UUID

import pytest
from clickhouse_connect.driver.exceptions import DatabaseError

from generator.cli import (
    EXIT_CLICKHOUSE,
    EXIT_OK,
    EXIT_USAGE,
    Report,
    RunConfig,
    main,
    render,
    run,
)
from generator.models import FraudLabel, FraudScenario, Payment
from generator.sink import (
    PAYMENTS_TABLE,
    ClickHouseSettings,
    ClickHouseSink,
    DryRunSink,
    Stored,
    count_rows,
    get_clickhouse_client,
    labels_table,
)

SMALL = RunConfig(seed=7, clients=60, days=6, victim_rate=0.2, alerts_path=None)


def number_after(pattern: str, text: str) -> int:
    match = re.search(pattern, text, re.MULTILINE)
    assert match
    return int(match.group(1))


def dry_run(config: RunConfig) -> tuple[Report, DryRunSink]:
    sink = DryRunSink()
    return run(config, sink), sink


def test_same_seed_gives_same_payment_ids() -> None:
    _, first = dry_run(SMALL)
    _, second = dry_run(SMALL)
    assert first.payments
    assert [p.id for p in first.payments] == [p.id for p in second.payments]
    assert first.labels == second.labels


DATASET_DIGEST = """
import hashlib
import sys
from pathlib import Path
from uuid import UUID

from generator.cli import RunConfig, run
from generator.sink import DryRunSink

alerts = Path(sys.argv[1])
sink = DryRunSink()
run(RunConfig(seed=7, clients=60, days=6, victim_rate=0.2, alerts_path=alerts), sink)
digest = hashlib.sha256()
for item in [*sink.payments, *sink.labels]:
    digest.update(item.model_dump_json().encode())
digest.update(alerts.read_bytes())
print(digest.hexdigest())
"""


def dataset_digest(hash_seed: str, alerts: Path) -> str:
    result = subprocess.run(
        [sys.executable, "-c", DATASET_DIGEST, str(alerts)],
        env={**os.environ, "PYTHONHASHSEED": hash_seed},
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def test_whole_dataset_is_reproducible_across_processes(tmp_path: Path) -> None:
    first = dataset_digest("1", tmp_path / "first.jsonl")
    second = dataset_digest("2", tmp_path / "second.jsonl")
    assert len(first) == 64
    assert first == second


def test_other_seed_gives_other_payment_ids() -> None:
    _, first = dry_run(SMALL)
    _, other = dry_run(SMALL.model_copy(update={"seed": 8}))
    assert {p.id for p in first.payments}.isdisjoint(p.id for p in other.payments)


def test_report_matches_dataset() -> None:
    report, sink = dry_run(SMALL)

    assert report.clients == SMALL.clients
    assert report.payments == len(sink.payments)
    assert report.fraud_payments == len(sink.labels) > 0
    assert sum(report.episodes.values()) == len({label.case_id for label in sink.labels})
    assert set(report.episodes) == set(FraudScenario)
    assert list(report.stages) == ["world", "payments", "fraud", "alerts", "sink"]
    assert all(seconds >= 0 for seconds in report.stages.values())
    assert report.stored is None


def test_render_shows_every_part_of_the_report() -> None:
    report, _ = dry_run(SMALL)
    text = render(report, "dry run")
    for line in ("clients:  60", f"payments: {report.payments}", "dry run: nothing written"):
        assert line in text
    assert re.search(r"fraud: +\d+ payments = \d+\.\d\d% of all", text)
    assert re.search(r"time: +world [\d.]+s, payments [\d.]+s, .* total [\d.]+s", text)


def test_alerts_written_where_asked(tmp_path: Path) -> None:
    path = tmp_path / "alerts.jsonl"
    report, _ = dry_run(SMALL.model_copy(update={"alerts_path": path}))
    assert len(path.read_text().splitlines()) == report.alerts


class FailingSink:
    def write(
        self,
        payments: Sequence[Payment],
        labels: Sequence[FraudLabel],
        timezones: Mapping[UUID, str],
    ) -> Stored | None:
        raise DatabaseError("sink is down")


def test_alerts_stay_untouched_when_sink_fails(tmp_path: Path) -> None:
    path = tmp_path / "alerts.jsonl"
    path.write_text("previous run\n")
    with pytest.raises(DatabaseError):
        run(SMALL.model_copy(update={"alerts_path": path}), FailingSink())
    assert path.read_text() == "previous run\n"


@pytest.mark.parametrize(
    ("flags", "field"),
    [(["--days", "2"], "days"), (["--clients", "0"], "clients"), (["--victim-rate", "0"], "rate")],
)
def test_bad_flags_exit_with_usage_error(
    flags: list[str], field: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--dry-run", *flags]) == EXIT_USAGE
    err = capsys.readouterr().err
    assert err.startswith("error: invalid flags:")
    assert field in err


def test_bad_ch_url_exits_with_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--ch-url", "ftp://localhost", "--clients", "5", "--days", "3"]) == EXIT_USAGE
    assert "http://user@host" in capsys.readouterr().err


def test_unreachable_clickhouse_is_one_short_line(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLICKHOUSE_PASSWORD", "hunter2")
    url = "http://default@127.0.0.1:1/antifraud"
    code = main(["--ch-url", url, "--clients", "5", "--days", "3", "--alerts", str(tmp_path / "a")])

    assert code == EXIT_CLICKHOUSE
    out, err = capsys.readouterr()
    assert out == ""
    assert err == (
        "error: ClickHouse at http://default@127.0.0.1:1/antifraud: "
        "server unreachable (Connection refused)\n"
    )


@pytest.mark.integration
def test_rerun_does_not_duplicate(scratch_db: ClickHouseSettings) -> None:
    with ClickHouseSink.connect(scratch_db) as sink:
        first = run(SMALL, sink)
        second = run(SMALL, sink)

    assert first.stored == second.stored == Stored(first.payments, first.fraud_payments)


@pytest.mark.integration
def test_main_writes_what_it_reports(
    scratch_db: ClickHouseSettings, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert scratch_db.password == os.environ["CLICKHOUSE_PASSWORD"]
    url = f"http://{scratch_db.username}@{scratch_db.host}:{scratch_db.port}/{scratch_db.database}"
    flags = ["--seed", "3", "--clients", "40", "--days", "5", "--victim-rate", "0.2"]

    assert main([*flags, "--ch-url", url, "--alerts", str(tmp_path / "a")]) == EXIT_OK

    out = capsys.readouterr().out
    payments = number_after(r"^payments: (\d+)$", out)
    fraud = number_after(r"^fraud: +(\d+) payments", out)
    client = get_clickhouse_client(scratch_db)
    try:
        assert count_rows(client, PAYMENTS_TABLE) == payments
        assert count_rows(client, labels_table(scratch_db.truth_database)) == fraud
    finally:
        client.close()
