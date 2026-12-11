# antifraud-copilot

Antifraud platform: Go services (`gateway`, `ingest`, `scoring`, `case-api`) plus Python `agent` and `generator`.

Run `make help` to see build, test, lint and run targets.

## Local infra

`cp .env.example .env`, then `make up` starts Kafka, ClickHouse, Redis, Postgres and Keycloak (`make ps`, `make logs`, `make down`).

Changed DB credentials in `.env` (e.g. `KEYCLOAK_DB_PASSWORD`) after the first `make up`? Run `make clean`: the Postgres init script runs only on an empty volume.
