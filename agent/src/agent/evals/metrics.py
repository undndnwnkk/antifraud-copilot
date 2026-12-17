import statistics
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from agent.dossier import Recommendation
from agent.evals.dataset import EvalCase
from agent.loop import Investigation


class CaseScore(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: UUID
    label: Literal["fraud", "legit"]
    scenario: str | None
    status: str
    recommendation: str | None
    predicted_scenario: str | None
    risk_score: int | None
    strict_ok: bool
    lenient_ok: bool
    scenario_ok: bool | None
    evidence_recall: float | None
    steps: int
    tool_calls: int
    seconds: float
    input_tokens: int
    output_tokens: int
    cost_nano_usd: int | None


class EvalReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    cases: int
    completed: int
    strict_accuracy: float
    lenient_accuracy: float
    fraud_caught: float | None
    legit_cleared: float | None
    scenario_accuracy: float | None
    evidence_recall: float | None
    median_seconds: float
    max_seconds: float
    median_tool_calls: float
    total_input_tokens: int
    total_output_tokens: int
    total_cost_nano_usd: int | None
    scores: list[CaseScore]


def score_case(eval_case: EvalCase, investigation: Investigation) -> CaseScore:
    dossier = investigation.dossier
    recommendation = dossier.recommendation if dossier else None
    if eval_case.label == "fraud":
        strict_ok = recommendation is Recommendation.LIKELY_FRAUD
        lenient_ok = recommendation in (Recommendation.LIKELY_FRAUD, Recommendation.NEEDS_REVIEW)
        scenario_ok = dossier is not None and dossier.scenario.value == eval_case.scenario
        visible = set(eval_case.visible_episode_payments)
        cited = {pid for item in dossier.evidence for pid in item.payment_ids} if dossier else set()
        evidence_recall = len(visible & cited) / len(visible) if visible else None
    else:
        strict_ok = recommendation is Recommendation.LIKELY_LEGIT
        lenient_ok = recommendation in (Recommendation.LIKELY_LEGIT, Recommendation.NEEDS_REVIEW)
        scenario_ok = None
        evidence_recall = None
    return CaseScore(
        case_id=eval_case.case.case_id,
        label=eval_case.label,
        scenario=eval_case.scenario,
        status=investigation.status,
        recommendation=recommendation.value if recommendation else None,
        predicted_scenario=dossier.scenario.value if dossier else None,
        risk_score=dossier.risk_score if dossier else None,
        strict_ok=strict_ok,
        lenient_ok=lenient_ok,
        scenario_ok=scenario_ok,
        evidence_recall=evidence_recall,
        steps=investigation.steps,
        tool_calls=sum(call.name != "submit_dossier" for call in investigation.tool_calls),
        seconds=investigation.elapsed_ms / 1000,
        input_tokens=investigation.usage.total_input_tokens,
        output_tokens=investigation.usage.output_tokens,
        cost_nano_usd=investigation.cost_nano_usd,
    )


def share(flags: list[bool]) -> float:
    return sum(flags) / len(flags) if flags else 0.0


def mean_or_none(values: list[float]) -> float | None:
    return statistics.fmean(values) if values else None


def build_report(model: str, scores: list[CaseScore]) -> EvalReport:
    if not scores:
        raise ValueError("no scored cases")
    fraud = [s for s in scores if s.label == "fraud"]
    legit = [s for s in scores if s.label == "legit"]
    costs = [s.cost_nano_usd for s in scores]
    return EvalReport(
        model=model,
        cases=len(scores),
        completed=sum(s.status == "completed" for s in scores),
        strict_accuracy=share([s.strict_ok for s in scores]),
        lenient_accuracy=share([s.lenient_ok for s in scores]),
        fraud_caught=share([s.strict_ok for s in fraud]) if fraud else None,
        legit_cleared=share([s.strict_ok for s in legit]) if legit else None,
        scenario_accuracy=mean_or_none([1.0 if s.scenario_ok else 0.0 for s in fraud]),
        evidence_recall=mean_or_none(
            [s.evidence_recall for s in fraud if s.evidence_recall is not None]
        ),
        median_seconds=statistics.median(s.seconds for s in scores),
        max_seconds=max(s.seconds for s in scores),
        median_tool_calls=statistics.median(s.tool_calls for s in scores),
        total_input_tokens=sum(s.input_tokens for s in scores),
        total_output_tokens=sum(s.output_tokens for s in scores),
        total_cost_nano_usd=None if any(c is None for c in costs) else sum(c or 0 for c in costs),
        scores=scores,
    )
