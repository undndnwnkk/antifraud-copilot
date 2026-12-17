# antifraud-copilot

A fintech antifraud system with an AI investigator. Synthetic payments stream through Kafka into Go services that score them in real time. When a payment raises an alert, a Python agent investigates the case: it runs SQL against the transaction history, checks the customer profile, searches fraud policies (RAG) and similar past cases, then writes a dossier. **The decision is always made by a human analyst** (approve / reject); the agent only advises.

## Architecture

Target architecture. Services are skeletons for now (see [Status](#status)).

```mermaid
flowchart LR
    gen["generator<br/>synthetic payments"] -->|payments| kafka[("Kafka")]
    kafka --> ingest["ingest"]
    kafka --> scoring["scoring"]
    ingest --> ch[("ClickHouse<br/>history")]
    scoring <--> redis[("Redis<br/>counters")]
    scoring -->|alert| caseapi["case-api"]
    caseapi --> pg[("Postgres<br/>cases")]
    caseapi -->|new case| agent["agent<br/>LangGraph + Claude Agent SDK"]
    agent -->|read-only SQL| ch
    agent -->|dossier| caseapi
    analyst(["Analyst"]) -->|approve / reject| gateway["gateway"]
    gateway --> caseapi
    keycloak["Keycloak<br/>OIDC"] -.->|tokens| gateway
```

**Stack:** Go · Kafka (KRaft) · ClickHouse · Redis · PostgreSQL · Keycloak · Python · LangGraph · Claude Agent SDK · Langfuse · Grafana · Docker → Kubernetes · Terraform

## Quick start

Requires Docker with Compose v2, Go 1.26+, `make`, about 6 GB of free RAM.

```bash
git clone https://github.com/undndnwnkk/antifraud-copilot.git
cd antifraud-copilot
cp .env.example .env && make up && make smoke
```

`make up` waits until every container is healthy; `make smoke` checks each one end to end and prints ✓/✗. Other targets: `make help`.

Create the ClickHouse schema with `make migrate` (goose; safe to rerun, `make migrate-status` shows what is applied), then fill it with synthetic payments (requires [uv](https://docs.astral.sh/uv/)): `make gen`. It prints a report and is safe to rerun: the tables are emptied before each write. See [generator/README.md](generator/README.md) for flags.

Changed DB credentials in `.env` after the first `make up`? Run `make clean && make up && make migrate` (deletes volumes): the Postgres init scripts run only on an empty volume. Volume from before the knowledge base (phase 4)? Postgres moved from the Alpine image (musl) to the pgvector image (glibc), which sorts text differently, so either start clean (`make clean && make up && make migrate && make gen`, deletes volumes) or keep the volume and run `make up knowledge-db migrate`, then `REINDEX DATABASE` in `cases` and `keycloak` (`docker exec postgres psql -U antifraud -d keycloak -c 'REINDEX DATABASE keycloak'`).

The agent's knowledge base needs a local [Ollama](https://ollama.com) with the embedding model: `ollama serve`, `ollama pull bge-m3`, then `make index-knowledge`.

## Ports

| Service           | Host port       | Notes                                         |
|-------------------|-----------------|-----------------------------------------------|
| Kafka             | 9092            | from containers: `kafka:29092`                |
| ClickHouse        | 8123 / 9000     | HTTP / native, users `default`, `agent_ro`    |
| Redis             | 6379            | password auth                                 |
| Postgres          | 5433            | DBs `cases`, `keycloak`, `knowledge` (pgvector) |
| Keycloak          | 8180            | admin console: http://localhost:8180          |
| gateway           | 8080            | Go services: `make run-<name>`, `GET /healthz` |
| ingest            | 8081            |                                               |
| scoring           | 8082            |                                               |
| case-api          | 8083            |                                               |

All infra ports are bound to `127.0.0.1` and configurable in `.env`.

## Status

- ✅ 0.1 Repo skeleton: Go services with `/healthz`, Makefile, golangci-lint
- ✅ 0.2 Local infra: Kafka, ClickHouse, Redis, Postgres, Keycloak in Docker Compose
- ✅ 0.3 Smoke test: `make smoke`
- ✅ 0.4 README and [CLAUDE.md](CLAUDE.md)
- ✅ 1 Synthetic payments generator with fraud scenarios and ground truth ([generator/](generator/README.md))
- ✅ 2 ClickHouse schema, `client_daily`, read-only `agent_ro`, agent query catalog ([benchmarks](docs/benchmarks.md))
- ✅ 3 AI agent: typed tools, tool loop with streaming, dossier with checked evidence, LangGraph review that waits for the analyst, MCP server ([agent/](agent/README.md))

- ✅ 4 RAG: fraud policies and typologies in pgvector, `bge-m3` embeddings via Ollama, `search_policies`, `search_similar_cases` ([agent/](agent/README.md#knowledge-base-rag))

Progress, measurements and what is left: [docs/PROGRESS.md](docs/PROGRESS.md).
