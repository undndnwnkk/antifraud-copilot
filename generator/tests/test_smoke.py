import subprocess
import sys
from pathlib import Path

import pytest

from generator import __version__
from generator.cli import EXIT_OK, EXIT_USAGE, main

SMALL_RUN = ["--dry-run", "--clients", "20", "--days", "5"]


def test_version_is_set() -> None:
    assert __version__


def test_main_dry_run_prints_report(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    alerts = tmp_path / "alerts.jsonl"
    assert main([*SMALL_RUN, "--alerts", str(alerts)]) == EXIT_OK
    out = capsys.readouterr().out
    assert "clients:  20" in out
    assert "dry run: nothing written" in out
    assert alerts.exists()


def test_python_m_generator_runs_dry(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "generator", *SMALL_RUN, "--alerts", str(tmp_path / "a.jsonl")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == EXIT_OK, result.stderr
    assert "payments:" in result.stdout


def test_main_rejects_unknown_flag() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--sink", "kafka"])
    assert exc.value.code == EXIT_USAGE
