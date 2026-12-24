import argparse
import io
import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import cast
from uuid import UUID

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import SecretStr

from agent.app import App
from agent.case import Case, Decision
from agent.case_api import ApiCaseStore, CaseApiError, CaseRefusedError, TokenSource
from agent.cli import EXIT_ERROR, cmd_investigate
from agent.graph import build_graph
from agent.llm.base import Usage
from agent.loop import EventSink, Investigation
from agent.store import CaseAlreadyDecidedError, CaseNotFoundError

CASE_ID = UUID(int=7)
CASE = {
    "id": str(CASE_ID),
    "payment_id": str(UUID(int=8)),
    "client_id": str(UUID(int=9)),
    "rule": "amount_spike",
    "alert_ts": "2026-11-02T05:39:00Z",
    "status": "queued",
    "created_at": "2026-12-17T10:00:00Z",
    "investigation": None,
    "decision_details": None,
}


class Keycloak:
    def __init__(self) -> None:
        self.issued = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        form = dict(item.split("=") for item in request.content.decode().split("&"))
        assert form["grant_type"] == "client_credentials"
        if form["client_secret"] != "s3cret":
            return httpx.Response(401, json={"error": "unauthorized_client"})
        self.issued += 1
        return httpx.Response(200, json={"access_token": f"t{self.issued}", "expires_in": 300})


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def client(handler: httpx.MockTransport) -> httpx.Client:
    return httpx.Client(base_url="http://case-api", transport=handler)


def make(
    api: Callable[[httpx.Request], httpx.Response], keycloak: Keycloak, clock: Clock | None = None
) -> ApiCaseStore:
    def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "keycloak":
            return keycloak(request)
        return api(request)

    http = client(httpx.MockTransport(route))
    tokens = TokenSource(
        http,
        "http://keycloak/realms/antifraud/protocol/openid-connect/token",
        "antifraud-agent",
        SecretStr("s3cret"),
        clock or Clock(),
    )
    return ApiCaseStore(http, tokens, sleep=lambda _: None)


def test_token_is_cached_until_close_to_expiry() -> None:
    keycloak, clock = Keycloak(), Clock()
    seen: list[str] = []

    def api(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["Authorization"])
        return httpx.Response(200, json=CASE)

    store = make(api, keycloak, clock)
    store.get_case(CASE_ID)
    store.get_case(CASE_ID)
    clock.now = 280
    store.get_case(CASE_ID)
    assert seen == ["Bearer t1", "Bearer t1", "Bearer t2"]


def test_rejected_token_is_refreshed_once() -> None:
    keycloak = Keycloak()
    calls: list[str] = []

    def api(request: httpx.Request) -> httpx.Response:
        calls.append(request.headers["Authorization"])
        if request.headers["Authorization"] == "Bearer t1":
            return httpx.Response(401, json={"error": "unauthorized"})
        return httpx.Response(200, json=CASE)

    case = make(api, keycloak).get_case(CASE_ID)
    assert case.case_id == CASE_ID and case.rule.value == "amount_spike"
    assert calls == ["Bearer t1", "Bearer t2"]


def test_bad_client_secret_is_reported() -> None:
    keycloak = Keycloak()
    http = client(httpx.MockTransport(keycloak))
    tokens = TokenSource(http, "http://keycloak/token", "antifraud-agent", SecretStr("wrong"))
    with pytest.raises(CaseApiError, match="refused the client credentials"):
        tokens.token()


def test_statuses_map_to_store_errors() -> None:
    responses = iter(
        [
            httpx.Response(503),
            httpx.Response(404, json={"error": "not_found", "message": "case not found"}),
            httpx.Response(409, json={"error": "decided", "message": "case already decided"}),
            httpx.Response(500, json={"error": "internal", "message": "internal error"}),
        ]
    )
    store = make(lambda _: next(responses), Keycloak())
    with pytest.raises(CaseNotFoundError, match="case not found"):
        store.get_case(CASE_ID)
    with pytest.raises(CaseAlreadyDecidedError):
        store.get_case(CASE_ID)
    with pytest.raises(CaseApiError, match="HTTP 500"):
        store.get_case(CASE_ID)


def investigation() -> Investigation:
    return Investigation(
        case_id=CASE_ID,
        status="failed",
        dossier=None,
        failure="time budget of 300 s is used up",
        model="claude-opus-5-5",
        steps=3,
        tool_calls=[],
        results=[],
        usage=Usage(input_tokens=10, output_tokens=2),
        cost_nano_usd=80_000,
        elapsed_ms=300_000.0,
    )


def test_investigation_goes_to_case_api_as_json() -> None:
    sent: list[httpx.Request] = []

    def api(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=CASE)

    make(api, Keycloak()).save_investigation(investigation())
    (request,) = sent
    assert request.method == "PUT"
    assert request.url.path == f"/cases/{CASE_ID}/investigation"
    assert request.headers["Content-Type"] == "application/json"
    assert json.loads(request.content)["failure"] == "time budget of 300 s is used up"


def test_investigation_and_decision_are_read_back() -> None:
    decided = {
        **CASE,
        "status": "rejected",
        "investigation": json.loads(investigation().model_dump_json()),
        "decision_details": {
            "action": "reject",
            "analyst": "analyst",
            "comment": "client confirmed",
            "decided_at": "2026-12-17T11:00:00Z",
        },
    }
    store = make(lambda _: httpx.Response(200, json=decided), Keycloak())
    read = store.get_investigation(CASE_ID)
    assert read is not None and read.cost_nano_usd == 80_000
    decision = store.get_decision(CASE_ID)
    assert decision is not None and decision.analyst == "analyst"
    store.record_decision(CASE_ID, decision)
    with pytest.raises(CaseApiError, match="case-api has reject"):
        store.record_decision(CASE_ID, decision.model_copy(update={"action": "approve"}))


def test_agent_never_records_a_decision_of_its_own() -> None:
    store = make(lambda _: httpx.Response(200, json=CASE), Keycloak())
    decision = Decision.model_validate(
        {"action": "approve", "analyst": "agent", "decided_at": "2026-12-17T11:00:00Z"}
    )
    with pytest.raises(CaseApiError, match="the agent never records one"):
        store.record_decision(CASE_ID, decision)


@pytest.mark.parametrize(
    ("status", "refused"), [(400, True), (413, True), (422, True), (403, False), (500, False)]
)
def test_only_a_refusal_of_the_document_is_final(status: int, refused: bool) -> None:
    store = make(lambda _: httpx.Response(status, json={"message": "no"}), Keycloak())
    with pytest.raises(CaseApiError) as err:
        store.get_case(CASE_ID)
    assert isinstance(err.value, CaseRefusedError) is refused


def test_a_keycloak_username_of_any_allowed_length_can_decide() -> None:
    decision = {
        "action": "reject",
        "analyst": "a" * 255,
        "comment": "",
        "decided_at": "2026-11-02T09:00:00Z",
    }
    body = CASE | {"status": "rejected", "decision_details": decision}
    store = make(lambda _: httpx.Response(200, json=body), Keycloak())
    stored = store.get_decision(CASE_ID)
    assert stored is not None and stored.analyst == "a" * 255


@pytest.mark.parametrize("status", ["new", "in_review"])
def test_cli_does_not_pay_for_a_dossier_case_api_would_refuse(status: str) -> None:
    def api(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=CASE | {"status": status})

    def investigator(case: Case, on_event: EventSink) -> Investigation:
        raise AssertionError("the investigation ran")

    store = make(api, Keycloak())
    graph = build_graph(store, investigator, InMemorySaver())
    app = cast(App, SimpleNamespace(store=store, graph=graph))
    out = io.StringIO()

    assert cmd_investigate(app, argparse.Namespace(case_id=CASE_ID), out) == EXIT_ERROR
    assert f"is {status}: an analyst has to ask for it first" in out.getvalue()
