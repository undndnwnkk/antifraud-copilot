from datetime import date, datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt


class DeviceType(StrEnum):
    IOS = "ios"
    ANDROID = "android"
    WEB = "web"


class Device(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    type: DeviceType


class Client(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    country: str
    city: str
    timezone: str
    registration_date: date
    device_id: UUID


class Card(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    client_id: UUID
    last4: str = Field(pattern=r"^\d{4}$")
    limit_kopecks: StrictInt = Field(gt=0)


class Merchant(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    name: str
    mcc: str = Field(pattern=r"^\d{4}$")
    country: str


class World(BaseModel):
    model_config = ConfigDict(frozen=True)

    clients: tuple[Client, ...]
    cards: tuple[Card, ...]
    merchants: tuple[Merchant, ...]
    devices: tuple[Device, ...]


class Operation(StrEnum):
    PURCHASE = "purchase"
    TRANSFER_IN = "transfer_in"
    TRANSFER_OUT = "transfer_out"
    CASH_WITHDRAWAL = "cash_withdrawal"


class PaymentStatus(StrEnum):
    APPROVED = "approved"
    DECLINED = "declined"


class Payment(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    ts: datetime
    client_id: UUID
    card_id: UUID
    merchant_id: UUID
    device_id: UUID | None
    operation: Operation
    status: PaymentStatus
    counterparty_id: UUID | None
    amount_kopecks: StrictInt = Field(gt=0)
    currency: str
    country: str
    mcc: str


class FraudScenario(StrEnum):
    CARD_TESTING = "card_testing"
    ATO = "ato"
    MONEY_MULE = "money_mule"


class FraudLabel(BaseModel):
    model_config = ConfigDict(frozen=True)

    payment_id: UUID
    scenario: FraudScenario
    case_id: UUID
    client_id: UUID
