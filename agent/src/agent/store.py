from pathlib import Path
from typing import Protocol
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict

from agent.case import AlertRule, Case, Decision
from agent.loop import Investigation

INVESTIGATION_FILE = "investigation.json"
DECISION_FILE = "decision.json"


class AlertRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    alert_id: UUID
    payment_id: UUID
    client_id: UUID
    ts: AwareDatetime
    rule: AlertRule

    def to_case(self) -> Case:
        return Case(
            case_id=self.alert_id,
            client_id=self.client_id,
            payment_id=self.payment_id,
            alert_ts=self.ts,
            rule=self.rule,
        )


class CaseNotFoundError(LookupError):
    pass


class CaseAlreadyDecidedError(RuntimeError):
    pass


class CaseStore(Protocol):
    def get_case(self, case_id: UUID) -> Case: ...

    def list_cases(self, limit: int, rule: AlertRule | None = None) -> list[Case]: ...

    def save_investigation(self, investigation: Investigation) -> None: ...

    def get_investigation(self, case_id: UUID) -> Investigation | None: ...

    def record_decision(self, case_id: UUID, decision: Decision) -> None: ...

    def get_decision(self, case_id: UUID) -> Decision | None: ...


class FixtureCaseStore:
    def __init__(self, alerts_path: Path, state_dir: Path) -> None:
        self._alerts_path = alerts_path
        self._state_dir = state_dir
        self._cases: dict[UUID, Case] | None = None

    def get_case(self, case_id: UUID) -> Case:
        case = self._load().get(case_id)
        if case is None:
            raise CaseNotFoundError(f"case {case_id} not found in {self._alerts_path}")
        return case

    def list_cases(self, limit: int, rule: AlertRule | None = None) -> list[Case]:
        cases = (case for case in self._load().values() if rule is None or case.rule is rule)
        return [case for _, case in zip(range(limit), cases, strict=False)]

    def save_investigation(self, investigation: Investigation) -> None:
        self.get_case(investigation.case_id)
        self._write(investigation.case_id, INVESTIGATION_FILE, investigation.model_dump_json())

    def get_investigation(self, case_id: UUID) -> Investigation | None:
        path = self._path(case_id, INVESTIGATION_FILE)
        return Investigation.model_validate_json(path.read_text()) if path.exists() else None

    def record_decision(self, case_id: UUID, decision: Decision) -> None:
        self.get_case(case_id)
        path = self._path(case_id, DECISION_FILE)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf-8") as out:
                out.write(decision.model_dump_json())
        except FileExistsError as err:
            raise CaseAlreadyDecidedError(f"case {case_id} already has a decision") from err

    def get_decision(self, case_id: UUID) -> Decision | None:
        path = self._path(case_id, DECISION_FILE)
        return Decision.model_validate_json(path.read_text()) if path.exists() else None

    def _load(self) -> dict[UUID, Case]:
        if self._cases is None:
            self._cases = {}
            with self._alerts_path.open(encoding="utf-8") as alerts:
                for line in alerts:
                    if line.strip():
                        case = AlertRecord.model_validate_json(line).to_case()
                        self._cases[case.case_id] = case
        return self._cases

    def _path(self, case_id: UUID, name: str) -> Path:
        return self._state_dir / str(case_id) / name

    def _write(self, case_id: UUID, name: str, body: str) -> None:
        path = self._path(case_id, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
        tmp.write_text(body, encoding="utf-8")
        tmp.replace(path)
