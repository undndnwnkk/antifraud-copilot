from typing import Any

import pytest

from agent.cli import parse_args, render_dossier, render_event, render_review
from agent.dossier import Dossier
from agent.llm.base import Usage

DOSSIER = {
    "recommendation": "needs_review",
    "scenario": "ato",
    "risk_score": 55,
    "summary": "New device at night.",
    "evidence": [
        {
            "ref": "E1",
            "claim": "device first seen",
            "payment_ids": ["00000000-0000-0000-0000-000000000001"],
        },
        {"ref": "E2", "claim": "usual check 181004 kopecks"},
    ],
    "next_steps": ["call the client"],
}


@pytest.mark.parametrize(
    ("event", "text"),
    [
        ({"kind": "text", "text": "Checking"}, "Checking"),
        ({"kind": "step", "step": 2}, "\n── step 2 ──\n"),
        ({"kind": "tool_call", "id": "a", "name": "velocity"}, "\n→ velocity\n"),
        (
            {
                "kind": "tool_result",
                "name": "client_history",
                "is_error": False,
                "ref": "E1",
                "rows": 200,
                "truncated": True,
                "elapsed_ms": 7.6,
                "error": None,
            },
            "← client_history E1: 200 rows, truncated, 8 ms\n",
        ),
        (
            {
                "kind": "tool_result",
                "name": "velocity",
                "is_error": True,
                "ref": None,
                "rows": 0,
                "truncated": False,
                "elapsed_ms": 0.1,
                "error": "invalid arguments",
            },
            "✗ velocity: invalid arguments\n",
        ),
        ({"kind": "unknown"}, ""),
    ],
)
def test_render_event(event: dict[str, Any], text: str) -> None:
    assert render_event(event) == text


def test_render_dossier_lists_evidence_with_payments() -> None:
    text = render_dossier(Dossier.model_validate(DOSSIER))
    assert "recommendation: needs_review (risk 55/100, scenario ato)" in text
    assert "  E1: device first seen [00000000-0000-0000-0000-000000000001]" in text
    assert "  E2: usual check 181004 kopecks" in text
    assert "  - call the client" in text


def test_render_review_of_failed_investigation_still_asks_the_analyst() -> None:
    text = render_review(
        {
            "case_id": "c1",
            "status": "failed",
            "failure": "the model refused to continue",
            "dossier": None,
            "error": None,
        }
    )
    assert "failure: the model refused to continue" in text
    assert "agent decide c1 approve|reject" in text


def test_decide_needs_an_analyst() -> None:
    with pytest.raises(SystemExit):
        parse_args(["decide", "00000000-0000-0000-0000-000000000001", "approve"])


def test_decide_accepts_only_approve_or_reject() -> None:
    with pytest.raises(SystemExit):
        parse_args(["decide", "00000000-0000-0000-0000-000000000001", "block", "--analyst", "a"])


def test_total_input_tokens_include_cache() -> None:
    usage = Usage(input_tokens=6, cache_read_tokens=3643, cache_write_tokens=6527)
    assert usage.total_input_tokens == 10176
