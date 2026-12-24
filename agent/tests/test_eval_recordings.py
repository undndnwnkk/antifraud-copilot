import argparse
import io
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from agent.evals.commands import EXIT_FAILED, EXIT_OK, cmd_eval_replay, tool_templates
from agent.evals.dataset import load_eval_set
from agent.evals.runner import RUNS_DIR, EvalRun, load_run, replay_eval, save_run
from agent.prompts import SUBMIT_DOSSIER

RECORDINGS = sorted(RUNS_DIR.glob("*.json"))


@pytest.mark.parametrize("path", RECORDINGS, ids=lambda path: path.stem)
def test_recorded_run_replays_to_the_same_dossiers(path: Path) -> None:
    run = load_run(path)
    replayed = replay_eval(run, tool_templates())
    assert replayed.differences == {}
    assert replayed.report == run.report


@pytest.mark.parametrize("path", RECORDINGS, ids=lambda path: path.stem)
def test_recorded_run_covers_the_current_eval_set(path: Path) -> None:
    run = load_run(path)
    assert [c.case.case_id for c in run.cases] == [c.case.case_id for c in load_eval_set()]


CLAUDE_RUN = RUNS_DIR / "claude-opus-5-5.json"


def replay_command(path: Path, case_ids: list[UUID] | None = None) -> tuple[int, str]:
    out = io.StringIO()
    code = cmd_eval_replay(argparse.Namespace(run=path, case_ids=case_ids, limit=None), out)
    return code, out.getvalue()


def drop_payment_ids(dossier: dict[str, Any]) -> None:
    for item in dossier["evidence"]:
        item["payment_ids"] = []


def lower_risk_score(dossier: dict[str, Any]) -> None:
    dossier["risk_score"] = 50 if dossier["risk_score"] >= 50 else 0


@pytest.mark.parametrize(
    ("change", "field"), [(drop_payment_ids, "evidence"), (lower_risk_score, "risk_score")]
)
def test_replay_fails_when_the_dossier_changes_under_the_same_verdict(
    change: Callable[[dict[str, Any]], None], field: str, tmp_path: Path
) -> None:
    raw = json.loads(CLAUDE_RUN.read_text())
    for record in raw["records"]:
        for response in record["responses"]:
            for call in response["tool_calls"]:
                if call["name"] == SUBMIT_DOSSIER:
                    change(call["arguments"])
    code, out = replay_command(save_run(EvalRun.model_validate(raw), tmp_path))
    assert code == EXIT_FAILED
    assert f"changed: {field}\n" in out


def test_replay_fails_when_model_responses_are_missing(tmp_path: Path) -> None:
    run = load_run(RUNS_DIR / "qwen3-8b.json")
    records = [
        record.model_copy(update={"responses": [], "tools": []})
        if record.investigation.status == "failed"
        else record
        for record in run.records
    ]
    code, _ = replay_command(save_run(run.model_copy(update={"records": records}), tmp_path))
    assert code == EXIT_FAILED


def test_replay_fails_on_a_case_that_is_not_in_the_recording() -> None:
    known = load_run(CLAUDE_RUN).cases[0].case.case_id
    assert replay_command(CLAUDE_RUN, [known])[0] == EXIT_OK
    code, out = replay_command(CLAUDE_RUN, [known, UUID(int=1)])
    assert code == EXIT_FAILED
    assert str(UUID(int=1)) in out
