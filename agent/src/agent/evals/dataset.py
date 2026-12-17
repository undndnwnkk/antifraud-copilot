import random
import re
from collections import defaultdict
from pathlib import Path
from typing import Literal
from uuid import UUID

from clickhouse_connect.driver.client import Client
from pydantic import AwareDatetime, BaseModel, ConfigDict, TypeAdapter

from agent.case import Case
from agent.store import FixtureCaseStore
from agent.tools.models import as_utc

EVALS_DIR = Path(__file__).resolve().parents[3] / "evals"
CASES_PATH = EVALS_DIR / "cases.jsonl"
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class EvalCase(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    case: Case
    label: Literal["fraud", "legit"]
    scenario: str | None
    episode_id: UUID | None
    visible_episode_payments: list[UUID]


class LabelledPayment(BaseModel):
    model_config = ConfigDict(frozen=True)

    payment_id: UUID
    scenario: str
    episode_id: UUID
    client_id: UUID
    ts: AwareDatetime


def load_labels(owner: Client, truth_database: str) -> list[LabelledPayment]:
    if not IDENTIFIER.fullmatch(truth_database):
        raise ValueError(f"not a database name: {truth_database!r}")
    rows = owner.query(
        f"SELECT l.payment_id, l.scenario, l.case_id, l.client_id, p.ts "
        f"FROM {truth_database}.fraud_labels AS l "
        f"INNER JOIN payments AS p ON p.id = l.payment_id"
    ).named_results()
    return [
        LabelledPayment(
            payment_id=row["payment_id"],
            scenario=row["scenario"],
            episode_id=row["case_id"],
            client_id=row["client_id"],
            ts=as_utc(row["ts"]),
        )
        for row in rows
    ]


def build_eval_set(
    cases: list[Case],
    labels: list[LabelledPayment],
    per_scenario: int,
    legit: int,
    seed: int,
) -> list[EvalCase]:
    by_payment = {label.payment_id: label for label in labels}
    episodes: dict[UUID, list[LabelledPayment]] = defaultdict(list)
    for label in labels:
        episodes[label.episode_id].append(label)
    fraud_clients = {label.client_id for label in labels}

    latest_alert: dict[UUID, Case] = {}
    for case in cases:
        hit = by_payment.get(case.payment_id)
        if hit is None:
            continue
        current = latest_alert.get(hit.episode_id)
        if current is None or case.alert_ts > current.alert_ts:
            latest_alert[hit.episode_id] = case

    rng = random.Random(seed)
    selected: list[EvalCase] = []
    by_scenario: dict[str, list[UUID]] = defaultdict(list)
    for episode_id in sorted(latest_alert, key=str):
        by_scenario[episodes[episode_id][0].scenario].append(episode_id)
    for scenario in sorted(by_scenario):
        chosen = rng.sample(by_scenario[scenario], min(per_scenario, len(by_scenario[scenario])))
        for episode_id in sorted(chosen, key=str):
            case = latest_alert[episode_id]
            visible = sorted(
                (p.payment_id for p in episodes[episode_id] if p.ts <= case.alert_ts),
                key=str,
            )
            selected.append(
                EvalCase(
                    case=case,
                    label="fraud",
                    scenario=scenario,
                    episode_id=episode_id,
                    visible_episode_payments=visible,
                )
            )

    clean = sorted(
        (case for case in cases if case.client_id not in fraud_clients),
        key=lambda case: str(case.case_id),
    )
    for case in rng.sample(clean, min(legit, len(clean))):
        selected.append(
            EvalCase(
                case=case,
                label="legit",
                scenario=None,
                episode_id=None,
                visible_episode_payments=[],
            )
        )
    return selected


def write_eval_set(cases: list[EvalCase], path: Path = CASES_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(case.model_dump_json() + "\n" for case in cases), encoding="utf-8")


def load_eval_set(path: Path = CASES_PATH) -> list[EvalCase]:
    adapter = TypeAdapter(EvalCase)
    return [adapter.validate_json(line) for line in path.read_text().splitlines() if line.strip()]


def all_cases(store: FixtureCaseStore) -> list[Case]:
    return store.list_cases(1_000_000)
