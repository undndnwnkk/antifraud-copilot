# antifraud-copilot

A fintech antifraud system with an AI investigator. Synthetic payments stream through Kafka into Go services that score them in real time. When a payment raises an alert, a Python agent investigates the case: it runs SQL against the transaction history, checks the customer profile, searches fraud policies (RAG) and similar past cases, then writes a dossier. **The decision is always made by a human analyst** (approve / reject); the agent only advises.

## Architecture

```mermaid
flowchart LR
    gen["generator<br/>synthetic payments"] -->|payments, key client_id| kafka[("Kafka")]
    kafka -->|payments| ingest["ingest<br/>idempotent, DLQ"]
    kafka -->|payments| scoring["scoring<br/>3 rules"]
    ingest --> ch[("ClickHouse<br/>history")]
    scoring <-->|counters, Lua| redis[("Redis")]
    scoring -->|alerts| kafka
    kafka -->|alerts| caseapi["case-api<br/>REST + outbox"]
    caseapi <--> pg[("Postgres<br/>cases")]
    caseapi -->|case-events| kafka
    kafka -->|case-events| agent["agent worker<br/>LangGraph + Claude"]
    agent -->|read-only SQL as agent_ro| ch
    agent -->|RAG| kb[("pgvector<br/>policies, case memory")]
    agent -->|dossier, client credentials| caseapi
    analyst(["Analyst<br/>React UI"]) -->|investigate, approve / reject| gateway["gateway<br/>JWT, roles"]
    gateway --> caseapi
    keycloak["Keycloak<br/>realm antifraud"] -.->|PKCE sign-in| analyst
    keycloak -.->|JWKS| gateway
    keycloak -.->|JWKS| caseapi
```

Contracts: [api/case-api.openapi.yaml](api/case-api.openapi.yaml) (REST) and [api/events.md](api/events.md) (Kafka topics).

**Stack:** Go · Kafka (KRaft) · ClickHouse · Redis · PostgreSQL · Keycloak · Python · LangGraph · Claude · React · Langfuse · Grafana · Docker · Kubernetes (kind, Helm) · Terraform · GitHub Actions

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

Volume from before phase 6? Run `make up cases-db migrate`: it adds the `case_api` role and the cases schema; Keycloak imports realm `antifraud` on its next start.

The agent's knowledge base needs a local [Ollama](https://ollama.com) with the embedding model: `ollama serve`, `ollama pull bge-m3`, then `make index-knowledge`.

## Kubernetes (kind)

The services run in a local kind cluster; the infra stays in Docker Compose and the cluster joins its network,
so pods reach `kafka`, `clickhouse`, `postgres`, `redis` and `keycloak` by name.

```bash
make up migrate        # infra first
make k8s-tools         # pinned kind, kubectl, helm, terraform into .tools/ (SHA-256 pinned in the Makefile)
make kind-deploy       # build images, Terraform: cluster + namespace, load images, Secret from .env, helm upgrade --install
make kind-down         # delete the cluster
```

kind maps the gateway to http://localhost:8080 and the UI to http://localhost:5173, the same URLs as local
development (stop locally running services first). The agent worker is deployed with 0 replicas, since every
investigation costs LLM tokens: `make helm-deploy HELM_ARGS="--set services.agent.replicas=1"`.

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
| analyst UI        | 5173            | `make ui-dev` (Vite)                          |

All infra ports are bound to `127.0.0.1` and configurable in `.env`.

## Run the pipeline

After `make up migrate` (and `ollama serve` with `bge-m3` plus `make index-knowledge` for the agent's RAG):

```bash
make run-ingest        # each in its own terminal; Go services read .env
make run-scoring
make run-case-api
make run-gateway
make gen GEN_ARGS="--sink kafka"   # 63,793 payments of seed 42 -> Kafka -> ClickHouse, 1,229 alerts -> cases
make worker            # agent worker: investigates cases an analyst queued, costs LLM tokens
make ui-install ui-dev # analyst UI on http://localhost:5173, sign in as analyst (password in .env)
```

Users of realm `antifraud` (passwords in `.env`): `analyst` decides, `auditor` reads. Tokens for scripts come
from the dev-only client `antifraud-dev`; the agent signs in as `antifraud-agent` (client credentials):

```bash
TOKEN=$(curl -s -d grant_type=password -d client_id=antifraud-dev -d username=analyst -d password=analyst \
  http://localhost:8180/realms/antifraud/protocol/openid-connect/token | jq -r .access_token)
curl -s -H "Authorization: Bearer $TOKEN" "http://localhost:8080/api/cases?status=new&limit=5"
curl -s -X POST -H "Authorization: Bearer $TOKEN" http://localhost:8080/api/cases/<id>/investigate
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"action":"reject","comment":"client confirmed"}' http://localhost:8080/api/cases/<id>/decision
```

## Status

- ✅ 0.1 Repo skeleton: Go services with `/healthz`, Makefile, golangci-lint
- ✅ 0.2 Local infra: Kafka, ClickHouse, Redis, Postgres, Keycloak in Docker Compose
- ✅ 0.3 Smoke test: `make smoke`
- ✅ 0.4 README and [CLAUDE.md](CLAUDE.md)
- ✅ 1 Synthetic payments generator with fraud scenarios and ground truth ([generator/](generator/README.md))
- ✅ 2 ClickHouse schema, `client_daily`, read-only `agent_ro`, agent query catalog ([benchmarks](docs/benchmarks.md))
- ✅ 3 AI agent: typed tools, tool loop with streaming, dossier with checked evidence, LangGraph review that waits for the analyst, MCP server ([agent/](agent/README.md))
- ✅ 4 RAG: fraud policies and typologies in pgvector, `bge-m3` embeddings via Ollama, `search_policies`, `search_similar_cases` ([agent/](agent/README.md#knowledge-base-rag))
- ✅ 5 Evals from ground truth with recording and replay in CI, Claude vs a local model, Prometheus, Grafana and Langfuse
- ✅ 6 Go services: ingest (idempotent, DLQ), scoring (Redis), case-api (Postgres, outbox), gateway (Keycloak JWT); generator to Kafka, agent worker on case-api
- ✅ 7 Analyst UI ([ui/](ui/)): React + Vite, Keycloak sign-in with Auth Code + PKCE, case queue, the agent's dossier with the data behind each claim, approve / reject for analysts, read-only for auditors
- ✅ 8 DevOps: images per service (non-root, health checks), Helm chart with limits and network policies, kind cluster by Terraform, GitHub Actions CI

Progress, measurements and what is left: [docs/PROGRESS.md](docs/PROGRESS.md).
