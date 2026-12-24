import time
from collections.abc import Callable
from typing import Any
from uuid import UUID

import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, SecretStr, ValidationError

from agent.case import AlertRule, Case, Decision
from agent.loop import Investigation
from agent.store import CaseAlreadyDecidedError, CaseNotFoundError

TOKEN_SLACK_SECONDS = 30
RETRY_STATUSES = {502, 503, 504}
REFUSED_STATUSES = {400, 413, 422}


class CaseApiError(RuntimeError):
    pass


class CaseRefusedError(CaseApiError):
    pass


class TokenSource:
    def __init__(
        self,
        http: httpx.Client,
        token_url: str,
        client_id: str,
        client_secret: SecretStr,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._http = http
        self._token_url = token_url
        self._client_id = client_id
        self._client_secret = client_secret
        self._clock = clock
        self._token: str | None = None
        self._expires_at = 0.0

    def token(self) -> str:
        if self._token is not None and self._clock() < self._expires_at:
            return self._token
        try:
            response = self._http.post(
                self._token_url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret.get_secret_value(),
                },
            )
        except httpx.HTTPError as err:
            raise CaseApiError(f"Keycloak unreachable: {type(err).__name__}") from err
        if response.status_code != 200:
            raise CaseApiError(
                f"Keycloak refused the client credentials of {self._client_id}: "
                f"HTTP {response.status_code}"
            )
        try:
            body = response.json()
            token = str(body["access_token"])
            lifetime = float(body.get("expires_in", 60))
        except (ValueError, KeyError, TypeError, AttributeError) as err:
            raise CaseApiError("Keycloak returned an unreadable token response") from err
        self._token = token
        self._expires_at = self._clock() + max(lifetime - TOKEN_SLACK_SECONDS, 0)
        return self._token

    def invalidate(self) -> None:
        self._token = None


class DecisionDetails(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    action: str
    analyst: str
    comment: str
    decided_at: AwareDatetime

    def to_decision(self) -> Decision:
        return Decision.model_validate(self.model_dump())


class CaseDetail(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    id: UUID
    payment_id: UUID
    client_id: UUID
    rule: AlertRule
    alert_ts: AwareDatetime
    status: str
    investigation: dict[str, Any] | None = None
    decision_details: DecisionDetails | None = None

    def to_case(self) -> Case:
        return Case(
            case_id=self.id,
            client_id=self.client_id,
            payment_id=self.payment_id,
            alert_ts=self.alert_ts,
            rule=self.rule,
        )


class CaseList(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    cases: list[CaseDetail]


class ApiCaseStore:
    def __init__(
        self,
        http: httpx.Client,
        tokens: TokenSource,
        attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = http
        self._tokens = tokens
        self._attempts = attempts
        self._sleep = sleep

    def _send(
        self,
        method: str,
        path: str,
        params: dict[str, int] | None = None,
        content: bytes | None = None,
    ) -> httpx.Response:
        refreshed = False
        for attempt in range(1, self._attempts + 1):
            headers = {"Authorization": f"Bearer {self._tokens.token()}"}
            if content is not None:
                headers["Content-Type"] = "application/json"
            try:
                response = self._http.request(
                    method, path, headers=headers, params=params, content=content
                )
            except httpx.TransportError as err:
                if attempt == self._attempts:
                    raise CaseApiError(f"case-api unreachable: {type(err).__name__}") from err
                self._sleep(0.5 * 2 ** (attempt - 1))
                continue
            if response.status_code == 401 and not refreshed:
                self._tokens.invalidate()
                refreshed = True
                continue
            if response.status_code in RETRY_STATUSES and attempt < self._attempts:
                self._sleep(0.5 * 2 ** (attempt - 1))
                continue
            return self._check(response, path)
        raise CaseApiError(f"case-api: {method} {path} failed after {self._attempts} attempts")

    @staticmethod
    def _check(response: httpx.Response, path: str) -> httpx.Response:
        if response.is_success:
            return response
        message = _message(response)
        if response.status_code == 404:
            raise CaseNotFoundError(f"{path}: {message}")
        if response.status_code == 409:
            raise CaseAlreadyDecidedError(f"{path}: {message}")
        if response.status_code in REFUSED_STATUSES:
            raise CaseRefusedError(f"case-api {path}: HTTP {response.status_code}: {message}")
        raise CaseApiError(f"case-api {path}: HTTP {response.status_code}: {message}")

    def detail(self, case_id: UUID) -> CaseDetail:
        response = self._send("GET", f"/cases/{case_id}")
        try:
            return CaseDetail.model_validate_json(response.content)
        except ValidationError as err:
            raise CaseApiError(f"case-api returned an unexpected case: {err}") from err

    def get_case(self, case_id: UUID) -> Case:
        return self.detail(case_id).to_case()

    def list_cases(self, limit: int, rule: AlertRule | None = None) -> list[Case]:
        response = self._send("GET", "/cases", params={"limit": min(max(limit, 1), 200)})
        cases = [c.to_case() for c in CaseList.model_validate_json(response.content).cases]
        return [case for case in cases if rule is None or case.rule is rule][:limit]

    def save_investigation(self, investigation: Investigation) -> None:
        self._send(
            "PUT",
            f"/cases/{investigation.case_id}/investigation",
            content=investigation.model_dump_json().encode(),
        )

    def get_investigation(self, case_id: UUID) -> Investigation | None:
        body = self.detail(case_id).investigation
        return Investigation.model_validate(body) if body is not None else None

    def record_decision(self, case_id: UUID, decision: Decision) -> None:
        stored = self.get_decision(case_id)
        if stored is None:
            raise CaseApiError(
                f"case {case_id} has no decision in case-api: analysts decide there, "
                "the agent never records one"
            )
        if stored.action != decision.action:
            raise CaseApiError(
                f"case {case_id}: case-api has {stored.action}, the review got {decision.action}"
            )

    def get_decision(self, case_id: UUID) -> Decision | None:
        details = self.detail(case_id).decision_details
        return details.to_decision() if details is not None else None


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:200]
    message = body.get("message") if isinstance(body, dict) else None
    return message if isinstance(message, str) else response.text[:200]
