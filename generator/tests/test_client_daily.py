from collections import defaultdict
from collections.abc import Sequence
from datetime import date
from uuid import UUID

import pytest

from generator import sink
from generator.behavior import generate_payments
from generator.clock import START
from generator.models import Operation, Payment, PaymentStatus
from generator.scenarios import inject_fraud
from generator.sink import ClickHouseSettings, get_clickhouse_client, replace_dataset
from generator.world import build_world, stage_rng

type DailyRow = tuple[UUID, date, int, int, int, int, int, int, int]

FROM_MV = """
SELECT
    client_id,
    day,
    sum(total_cnt),
    sum(approved_cnt),
    sum(declined_cnt),
    sum(sum_kopecks),
    max(max_kopecks),
    uniqExactMerge(uniq_merchants),
    uniqExactMerge(uniq_countries)
FROM client_daily
WHERE client_id IN %(clients)s
GROUP BY client_id, day
"""

FROM_PAYMENTS = """
SELECT
    client_id,
    toDate(ts) AS day,
    count(),
    countIf(status = 'approved'),
    countIf(status = 'declined'),
    sumIf(amount_kopecks, status = 'approved'),
    maxIf(amount_kopecks, status = 'approved'),
    uniqExact(merchant_id),
    uniqExact(country)
FROM payments
WHERE operation != 'transfer_in' AND client_id IN %(clients)s
GROUP BY client_id, day
"""


def expected_daily(payments: Sequence[Payment], clients: set[UUID]) -> list[DailyRow]:
    by_day: dict[tuple[UUID, date], list[Payment]] = defaultdict(list)
    for p in payments:
        if p.client_id in clients and p.operation != Operation.TRANSFER_IN:
            by_day[(p.client_id, p.ts.date())].append(p)
    rows: list[DailyRow] = []
    for (client_id, day), group in by_day.items():
        approved = [p.amount_kopecks for p in group if p.status == PaymentStatus.APPROVED]
        rows.append(
            (
                client_id,
                day,
                len(group),
                len(approved),
                sum(p.status == PaymentStatus.DECLINED for p in group),
                sum(approved),
                max(approved, default=0),
                len({p.merchant_id for p in group}),
                len({p.country for p in group}),
            )
        )
    return rows


def pick_clients(payments: Sequence[Payment]) -> set[UUID]:
    declined = sorted({p.client_id for p in payments if p.status == PaymentStatus.DECLINED})
    incoming = sorted({p.client_id for p in payments if p.operation == Operation.TRANSFER_IN})
    everyone = sorted({p.client_id for p in payments})
    assert declined and incoming
    return {declined[0], incoming[0], *everyone[:3]}


def normalize(rows: Sequence[Sequence[object]]) -> list[tuple[object, ...]]:
    return sorted((tuple(row) for row in rows), key=lambda row: (str(row[0]), str(row[1])))


@pytest.mark.integration
def test_client_daily_matches_payments(
    scratch_db: ClickHouseSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sink, "BATCH_SIZE", 500)
    world = build_world(7, 60)
    honest, profiles = generate_payments(stage_rng(7, "payments"), world, START, 10)
    payments, labels = inject_fraud(stage_rng(7, "fraud"), world, honest, profiles, 0.3, START, 10)
    clients = pick_clients(payments)
    expected = expected_daily(payments, clients)

    interleaved = payments[::2] + payments[1::2]

    client = get_clickhouse_client(scratch_db)
    try:
        client.command("SYSTEM STOP MERGES client_daily")
        for _ in range(2):
            replace_dataset(client, interleaved, labels, scratch_db.truth_database)

        params = {"clients": sorted(clients)}
        from_mv = normalize(client.query(FROM_MV, parameters=params).result_rows)
        from_payments = normalize(client.query(FROM_PAYMENTS, parameters=params).result_rows)
        parts = client.query(
            "SELECT count() FROM client_daily WHERE client_id IN %(clients)s", parameters=params
        ).result_rows[0][0]
    finally:
        client.close()

    assert len({row[0] for row in expected}) == len(clients)
    assert int(parts) > len(expected)
    assert from_mv == from_payments == normalize(expected)
