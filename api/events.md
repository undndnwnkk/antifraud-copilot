# Kafka topics and events

All values are JSON (UTF-8), keys are strings. Money is integer kopecks, times are RFC 3339 in UTC.
Topics are created by `make topics` (part of `make up`).

| topic | partitions | key | producer | consumers |
|---|---|---|---|---|
| `payments` | 6 | `client_id` | generator (`--sink kafka`) | ingest, scoring |
| `payments.dlq` | 1 | as received | ingest | people |
| `alerts` | 3 | `client_id` | scoring | case-api |
| `alerts.dlq` | 1 | as received | case-api | people |
| `case-events` | 3 | `case_id` | case-api outbox relay | agent worker |

The key decides the partition, so all payments of one client arrive in order at one consumer.
Ingest, scoring and case-api are idempotent: every topic is delivered at least once.

## payments

```json
{
  "id": "c1e73d35-ea09-8e9b-935c-c7d9813123b0",
  "ts": "2026-11-01T00:01:00Z",
  "client_id": "097913a0-e7d9-0c1b-a59c-aeed6c097204",
  "card_id": "42264ba4-0775-d778-22ed-1e2545d07382",
  "merchant_id": "06cb0fb3-9a1d-e644-815e-f6d13b8faa18",
  "device_id": "76d32b96-4f7f-963e-d3c5-44a3cc0b200d",
  "operation": "purchase",
  "status": "approved",
  "counterparty_id": null,
  "amount_kopecks": 49800,
  "currency": "RUB",
  "country": "RU",
  "mcc": "5411",
  "client_timezone": "Europe/Moscow"
}
```

`operation`: `purchase`, `transfer_in`, `transfer_out`, `cash_withdrawal`; `status`: `approved`, `declined`;
`device_id` and `counterparty_id` may be null. `client_timezone` (IANA) comes from the client profile; scoring
needs it for the night rule. A record whose key is not its `client_id`, or that fails validation
(`internal/payment`), goes to `payments.dlq` unchanged, with headers `dlq-error`, `dlq-topic`, `dlq-partition`,
`dlq-offset`. The reason in `dlq-error` is cut to 1 KiB. A record too large to be copied with these headers keeps
only the first 64 KiB of its value and 1 KiB of its key, loses its own headers and gets `dlq-value-size`; the
original is still at its origin offset.

`ts` must be from 2000-01-01 to 2100-01-01.

## alerts

```json
{
  "alert_id": "810a926c-40d2-514d-ae8f-69d21a388121",
  "payment_id": "8d522504-480b-2e64-dbca-10ec52513d47",
  "client_id": "65339cf0-7ce4-770e-32b7-3d808f2e08d3",
  "ts": "2026-11-02T05:39:00Z",
  "rule": "amount_spike"
}
```

`rule`: `amount_spike`, `new_device_at_night`, `burst`. `alert_id` is UUIDv5 of the rule name in the namespace
of `payment_id`, the same as the generator's offline detector, so a redelivered payment gives the same alert
and case-api creates the case once. The alert id is the case id.

## case-events

Written to the `outbox` table in the same transaction as the change, published by the relay. Headers:
`event-id` (outbox id, grows) and `event-type`.

| type | when | extra fields |
|---|---|---|
| `case.created` | a new alert became a case | `case` (as in `GET /cases/{id}` without dossier) |
| `case.investigation_requested` | an analyst asked for an investigation, or `AUTO_INVESTIGATE=true` | `requested_by` |
| `case.investigated` | the agent attached a dossier | `recommendation` (null for a failed investigation) |
| `case.decided` | an analyst approved or rejected | `decision`: `action`, `analyst`, `comment`, `decided_at` |

```json
{
  "type": "case.decided",
  "case_id": "8cfb1806-3186-5fe9-99a9-c63d90b5cf5b",
  "occurred_at": "2026-12-17T21:03:23.257888Z",
  "decision": {"action": "reject", "analyst": "analyst", "comment": "client confirmed", "decided_at": "2026-12-17T21:03:23.257888Z"}
}
```

`approve` means the payment is legitimate, `reject` means fraud is confirmed.
