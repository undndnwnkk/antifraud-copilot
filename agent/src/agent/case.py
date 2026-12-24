from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from agent.tools.models import CaseScope


class AlertRule(StrEnum):
    AMOUNT_SPIKE = "amount_spike"
    NEW_DEVICE_AT_NIGHT = "new_device_at_night"
    BURST = "burst"


RULE_DESCRIPTIONS = {
    AlertRule.AMOUNT_SPIKE: "an outgoing payment over 5 times the client's average so far",
    AlertRule.NEW_DEVICE_AT_NIGHT: "a payment from a device not seen before, between 00:00 and "
    "06:00 in the client's timezone",
    AlertRule.BURST: "more than 5 payments within 10 minutes",
}


class Case(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    case_id: UUID
    client_id: UUID
    payment_id: UUID
    alert_ts: AwareDatetime
    rule: AlertRule

    def scope(self) -> CaseScope:
        return CaseScope(client_id=self.client_id, at=self.alert_ts, case_id=self.case_id)


class Decision(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    action: Literal["approve", "reject"]
    analyst: str = Field(min_length=1, max_length=255)
    comment: str = Field(default="", max_length=1000)
    decided_at: AwareDatetime
