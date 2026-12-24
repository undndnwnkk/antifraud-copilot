from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from agent.dossier import Dossier, Recommendation, Scenario
from agent.tools.registry import ToolResult

ALERT_PAYMENT = UUID(int=1)
BURST_PAYMENT = UUID(int=2)
OTHER_PAYMENT = UUID(int=3)

RESULTS = {
    "E1": ToolResult(
        ref="E1",
        tool="client_history",
        arguments={"days": 7},
        columns=["id"],
        rows=[[str(BURST_PAYMENT)]],
        truncated=False,
        payment_ids=frozenset({BURST_PAYMENT}),
    ),
    "E2": ToolResult(
        ref="E2",
        tool="velocity",
        arguments={"minutes": 30},
        columns=["payments_cnt"],
        rows=[[7]],
        truncated=False,
        payment_ids=frozenset(),
    ),
}
CONTEXT = {"results": RESULTS, "known_payment_ids": {ALERT_PAYMENT}}


def dossier(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "recommendation": "likely_fraud",
        "scenario": "card_testing",
        "risk_score": 85,
        "summary": "Seven payments in 30 minutes, five declined, then a large one.",
        "evidence": [
            {"ref": "E2", "claim": "7 payments in 30 minutes, 5 declined"},
            {"ref": "E1", "claim": "burst payment", "payment_ids": [str(BURST_PAYMENT)]},
        ],
    }
    body.update(overrides)
    return body


def test_valid_dossier() -> None:
    parsed = Dossier.model_validate(dossier(), context=CONTEXT)
    assert parsed.recommendation is Recommendation.LIKELY_FRAUD
    assert parsed.scenario is Scenario.CARD_TESTING
    assert parsed.next_steps == []


def test_alert_payment_may_be_cited_from_any_result() -> None:
    evidence = [{"ref": "E2", "claim": "alert payment", "payment_ids": [str(ALERT_PAYMENT)]}]
    Dossier.model_validate(dossier(evidence=evidence), context=CONTEXT)


def test_unknown_ref_is_rejected() -> None:
    with pytest.raises(ValidationError, match="E9 is not a ref of a successful tool result"):
        Dossier.model_validate(
            dossier(evidence=[{"ref": "E9", "claim": "made up"}]), context=CONTEXT
        )


def test_payment_not_in_the_cited_result_is_rejected() -> None:
    evidence = [{"ref": "E1", "claim": "x", "payment_ids": [str(OTHER_PAYMENT)]}]
    with pytest.raises(ValidationError, match=f"E1 does not contain payments {OTHER_PAYMENT}"):
        Dossier.model_validate(dossier(evidence=evidence), context=CONTEXT)


def test_an_empty_result_can_support_a_dossier_but_not_carry_it_alone() -> None:
    empty = RESULTS["E1"].model_copy(update={"ref": "E3", "rows": [], "payment_ids": frozenset()})
    context = CONTEXT | {"results": RESULTS | {"E3": empty}}
    nothing_found = {"ref": "E3", "claim": "no payments from other countries"}
    with pytest.raises(ValidationError, match="must cite a non-empty result"):
        Dossier.model_validate(dossier(evidence=[nothing_found]), context=context)
    supported = [nothing_found, {"ref": "E2", "claim": "7 payments in 30 minutes"}]
    Dossier.model_validate(dossier(evidence=supported), context=context)


def test_without_context_refs_are_not_checked() -> None:
    Dossier.model_validate(dossier(evidence=[{"ref": "E9", "claim": "stored earlier"}]))


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"risk_score": 30}, "likely_fraud needs risk_score >= 50"),
        ({"scenario": "none"}, "likely_fraud needs a scenario other than none"),
        (
            {"recommendation": "likely_legit", "risk_score": 70},
            "likely_legit needs risk_score < 50",
        ),
        ({"risk_score": 101}, "less than or equal to 100"),
        ({"evidence": []}, "at least 1 item"),
        ({"decision": "approve"}, "Extra inputs are not permitted"),
        ({"evidence": [{"ref": "2", "claim": "x"}]}, "String should match pattern"),
    ],
)
def test_inconsistent_dossier_is_rejected(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Dossier.model_validate(dossier(**overrides), context=CONTEXT)


def test_needs_review_allows_any_score() -> None:
    for score in (0, 50, 100):
        Dossier.model_validate(
            dossier(recommendation="needs_review", scenario="none", risk_score=score),
            context=CONTEXT,
        )


def test_schema_has_no_decision_field() -> None:
    properties = Dossier.model_json_schema()["properties"]
    assert "decision" not in properties
    assert set(properties) == {
        "recommendation",
        "scenario",
        "risk_score",
        "summary",
        "evidence",
        "next_steps",
    }
