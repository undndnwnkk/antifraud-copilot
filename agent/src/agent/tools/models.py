from datetime import UTC, datetime
from typing import Annotated, Any, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    ValidationInfo,
    field_validator,
    model_validator,
)

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


type UtcDatetime = Annotated[datetime, AfterValidator(as_utc)]


class CaseScope(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    client_id: UUID
    at: AwareDatetime
    case_id: UUID | None = None


class ToolInput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    at: AwareDatetime | None = Field(
        default=None,
        description=(
            "Moment to look back from, ISO 8601 with a timezone. "
            "Defaults to the alert time and must not be later than it."
        ),
    )

    @field_validator("at")
    @classmethod
    def not_before_epoch(cls, at: datetime | None) -> datetime | None:
        if at is not None and at < EPOCH:
            raise ValueError("must not be earlier than 1970")
        return at

    @field_validator("at")
    @classmethod
    def not_after_alert(cls, at: datetime | None, info: ValidationInfo) -> datetime | None:
        scope = scope_from(info)
        if at is not None and scope is not None and at > scope.at:
            raise ValueError(f"must not be later than the alert time {scope.at.isoformat()}")
        return at


def scope_from(info: ValidationInfo) -> CaseScope | None:
    context: Any = info.context
    if isinstance(context, dict):
        scope = context.get("scope")
        if isinstance(scope, CaseScope):
            return scope
    return None


class HistoryInput(ToolInput):
    days: int = Field(default=7, ge=1, le=90, description="Look-back window in days.")


class BaselineInput(ToolInput):
    days: int = Field(
        default=30, ge=1, le=90, description="Days before the day of `at` to build the norm from."
    )


class VelocityInput(ToolInput):
    minutes: int = Field(default=30, ge=1, le=1440, description="Window in minutes before `at`.")


class NewEntitiesInput(ToolInput):
    days: int = Field(default=30, ge=1, le=90, description="History in days to compare against.")
    hours: int = Field(
        default=24, ge=1, le=168, description="Recent window in hours where entities count as new."
    )

    @model_validator(mode="after")
    def recent_window_inside_history(self) -> Self:
        if self.hours >= self.days * 24:
            raise ValueError("hours must be shorter than days * 24")
        return self


class GeoJumpsInput(ToolInput):
    days: int = Field(default=7, ge=1, le=90, description="Look-back window in days.")


class InThenOutInput(ToolInput):
    days: int = Field(default=7, ge=1, le=90, description="Look-back window in days.")
    hours: int = Field(
        default=24,
        ge=1,
        le=168,
        description="How soon after an incoming transfer outgoing payments count.",
    )


class Row(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class PaymentRow(Row):
    id: UUID
    ts: UtcDatetime
    operation: str
    status: str
    amount_kopecks: StrictInt
    currency: str
    merchant_id: UUID
    mcc: str
    country: str
    device_id: UUID | None
    card_id: UUID
    counterparty_id: UUID | None


class BaselineRow(Row):
    active_days: StrictInt
    payments_cnt: StrictInt
    approved_payments_cnt: StrictInt
    declined_payments_cnt: StrictInt
    payments_per_active_day: float | None
    avg_check_kopecks: StrictInt | None
    max_check_kopecks: StrictInt
    merchants: StrictInt
    countries: StrictInt


class VelocityRow(Row):
    payments_cnt: StrictInt
    declined_cnt: StrictInt
    sum_kopecks: StrictInt
    approved_kopecks: StrictInt
    merchants: StrictInt
    cards: StrictInt
    first_ts: UtcDatetime | None
    last_ts: UtcDatetime | None

    @field_validator("first_ts", "last_ts")
    @classmethod
    def epoch_means_none(cls, ts: datetime | None) -> datetime | None:
        return None if ts == EPOCH else ts


class NewEntityRow(Row):
    kind: str
    entity: str
    first_seen: UtcDatetime
    payments_cnt: StrictInt


class GeoJumpRow(Row):
    payment_id: UUID
    ts: UtcDatetime
    prev_ts: UtcDatetime
    prev_country: str
    country: str
    minutes_since_prev: StrictInt


class InThenOutRow(Row):
    in_payment_id: UUID
    in_ts: UtcDatetime
    in_kopecks: StrictInt
    out_kopecks: StrictInt
    out_cnt: StrictInt
    last_out_ts: UtcDatetime
