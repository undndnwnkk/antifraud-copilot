-- +goose ENVSUB ON
-- +goose Up
CREATE TABLE IF NOT EXISTS cases (
    id uuid PRIMARY KEY,
    payment_id uuid NOT NULL,
    client_id uuid NOT NULL,
    rule text NOT NULL CHECK (rule IN ('amount_spike', 'new_device_at_night', 'burst')),
    alert_ts timestamptz NOT NULL,
    status text NOT NULL DEFAULT 'new'
        CHECK (status IN ('new', 'queued', 'in_review', 'approved', 'rejected')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS cases_status_alert_ts ON cases (status, alert_ts DESC, id);
CREATE INDEX IF NOT EXISTS cases_alert_ts ON cases (alert_ts DESC, id);

CREATE TABLE IF NOT EXISTS investigations (
    case_id uuid PRIMARY KEY REFERENCES cases (id),
    status text NOT NULL CHECK (status IN ('completed', 'failed')),
    recommendation text CHECK (recommendation IN ('likely_fraud', 'needs_review', 'likely_legit')),
    scenario text,
    risk_score integer CHECK (risk_score BETWEEN 0 AND 100),
    model text NOT NULL,
    body jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((status = 'completed') = (recommendation IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS decisions (
    case_id uuid PRIMARY KEY REFERENCES cases (id),
    action text NOT NULL CHECK (action IN ('approve', 'reject')),
    analyst text NOT NULL CHECK (analyst <> ''),
    comment text NOT NULL DEFAULT '',
    decided_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS outbox (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    topic text NOT NULL,
    key text NOT NULL,
    event_type text NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz
);

CREATE INDEX IF NOT EXISTS outbox_unpublished ON outbox (id) WHERE published_at IS NULL;

GRANT SELECT, INSERT, UPDATE ON cases, investigations, outbox
    TO ${CASE_API_DB_USER?set CASE_API_DB_USER};
GRANT SELECT, INSERT ON decisions TO ${CASE_API_DB_USER?set CASE_API_DB_USER};

-- +goose Down
DROP TABLE IF EXISTS outbox;
DROP TABLE IF EXISTS decisions;
DROP TABLE IF EXISTS investigations;
DROP TABLE IF EXISTS cases;
