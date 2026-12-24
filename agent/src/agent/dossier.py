from collections.abc import Mapping
from enum import StrEnum
from typing import Any, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, model_validator

from agent.tools.registry import ToolResult

FRAUD_RISK_FROM = 50


class Recommendation(StrEnum):
    LIKELY_FRAUD = "likely_fraud"
    NEEDS_REVIEW = "needs_review"
    LIKELY_LEGIT = "likely_legit"


class Scenario(StrEnum):
    CARD_TESTING = "card_testing"
    ATO = "ato"
    MONEY_MULE = "money_mule"
    OTHER = "other"
    NONE = "none"


class Evidence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    ref: str = Field(
        pattern=r"^E[1-9][0-9]*$",
        description="The `ref` of the tool result this finding rests on, e.g. E2.",
    )
    claim: str = Field(
        min_length=1,
        max_length=500,
        description="What the data shows, with exact numbers; amounts in kopecks or rubles.",
    )
    payment_ids: list[UUID] = Field(
        default_factory=list,
        max_length=50,
        description="Ids of payments from that result that the claim is about, if any.",
    )


class Dossier(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    recommendation: Recommendation = Field(
        description="A suggestion to the analyst, not a decision: the analyst approves or rejects."
    )
    scenario: Scenario = Field(description="The fraud pattern the evidence matches, or none.")
    risk_score: int = Field(
        ge=0,
        le=100,
        description=f"0-100. likely_fraud needs {FRAUD_RISK_FROM} or more, "
        f"likely_legit less than {FRAUD_RISK_FROM}.",
    )
    summary: str = Field(min_length=1, max_length=2000, description="Short case summary.")
    evidence: list[Evidence] = Field(min_length=1, max_length=20)
    next_steps: list[str] = Field(
        default_factory=list,
        max_length=5,
        description="Checks the analyst could still make, e.g. call the client.",
    )

    @model_validator(mode="after")
    def consistent_verdict(self) -> Self:
        match self.recommendation:
            case Recommendation.LIKELY_FRAUD:
                if self.risk_score < FRAUD_RISK_FROM:
                    raise ValueError(f"likely_fraud needs risk_score >= {FRAUD_RISK_FROM}")
                if self.scenario is Scenario.NONE:
                    raise ValueError("likely_fraud needs a scenario other than none")
            case Recommendation.LIKELY_LEGIT:
                if self.risk_score >= FRAUD_RISK_FROM:
                    raise ValueError(f"likely_legit needs risk_score < {FRAUD_RISK_FROM}")
        return self

    @model_validator(mode="after")
    def evidence_matches_tool_results(self, info: ValidationInfo) -> Self:
        context: Any = info.context
        if not isinstance(context, dict) or "results" not in context:
            return self
        results: Mapping[str, ToolResult] = context["results"]
        known_payments: set[UUID] = set(context.get("known_payment_ids", ()))
        problems = []
        if not any(
            item.ref in results
            and results[item.ref].source == "client_data"
            and results[item.ref].rows
            for item in self.evidence
        ):
            problems.append(
                "at least one evidence item must cite a non-empty result with this client's data; "
                "policies and similar cases are context, not evidence about the client"
            )
        for item in self.evidence:
            result = results.get(item.ref)
            if result is None:
                problems.append(f"{item.ref} is not a ref of a successful tool result")
                continue
            unknown = [
                str(payment_id)
                for payment_id in item.payment_ids
                if payment_id not in result.payment_ids and payment_id not in known_payments
            ]
            if unknown:
                problems.append(f"{item.ref} does not contain payments {', '.join(unknown)}")
        if problems:
            raise ValueError("; ".join(problems))
        return self
