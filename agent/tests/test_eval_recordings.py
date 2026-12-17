from pathlib import Path

import pytest

from agent.evals.commands import tool_templates
from agent.evals.dataset import load_eval_set
from agent.evals.runner import RUNS_DIR, load_run, replay_eval
from agent.loop import Budget

RECORDINGS = sorted(RUNS_DIR.glob("*.json"))


@pytest.mark.parametrize("path", RECORDINGS, ids=lambda path: path.stem)
def test_recorded_run_replays_to_the_same_dossiers(path: Path) -> None:
    run = load_run(path)
    replayed = replay_eval(run, tool_templates(), Budget(max_steps=50, max_seconds=3600), 100)
    for before, after in zip(run.report.scores, replayed.scores, strict=True):
        assert (after.recommendation, after.predicted_scenario, after.status) == (
            before.recommendation,
            before.predicted_scenario,
            before.status,
        ), before.case_id
    assert replayed.strict_accuracy == run.report.strict_accuracy


@pytest.mark.parametrize("path", RECORDINGS, ids=lambda path: path.stem)
def test_recorded_run_covers_the_current_eval_set(path: Path) -> None:
    run = load_run(path)
    assert [c.case.case_id for c in run.cases] == [c.case.case_id for c in load_eval_set()]
