# antifraud-copilot

[![ci](https://github.com/undndnwnkk/antifraud-copilot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/undndnwnkk/antifraud-copilot/actions/workflows/ci.yml)
[![agent-eval](https://github.com/undndnwnkk/antifraud-copilot/actions/workflows/agent-eval.yml/badge.svg?branch=main)](https://github.com/undndnwnkk/antifraud-copilot/actions/workflows/agent-eval.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A fintech antifraud system with an AI investigator. Synthetic card payments stream through Kafka into Go
services that store and score them in real time. An alert becomes a case; on an analyst's request a Python agent
built on LangGraph and Claude investigates it. The agent runs read-only SQL over the client's history, searches
fraud policies (RAG) and similar decided cases, and writes a dossier in which every claim points at the data
behind it. **The decision is always made by a human analyst** (approve / reject); the agent and the rules only
suggest.

![Case page: the agent's dossier, the payments behind a claim, and the analyst's decision panel](docs/images/case.png)

*Case `5db29b89` with the dossier from the recorded Claude eval run. E1 is open: the payments the claim names are
highlighted in the query result.*

**Results, measured on a laptop** (details in [Measurements](#measurements)):

- **Agent accuracy:** Claude investigates a case in a median of 18.4 s for about $0.08. In one run on 12
  cases labelled from ground truth: strict accuracy 0.92 (11 of 12), every fraud case flagged, evidence recall
  1.00. The same tools with a local `qwen3:8b` got 0.25.
- **Streaming scoring:** reproduces the reference detector exactly, 1,229 of 1,229 alerts on 63,793 payments, at
  about 31,000 payments/s. Ingest replays the whole topic with 0 duplicates.
- **End to end:** an analyst presses "investigate" and the dossier is in case-api 25.6 s later (Claude,
  $0.072); the UI shows it on its next refresh.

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

A case from alert to decision:

```mermaid
sequenceDiagram
    participant S as scoring
    participant C as case-api
    participant K as Kafka case-events
    participant A as agent worker
    participant U as analyst (UI)
    S->>C: alert (Kafka alerts)
    C->>K: case.created (outbox)
    U->>C: POST /cases/{id}/investigate
    C->>K: case.investigation_requested
    K->>A: request
    A->>A: tool loop: SQL as agent_ro, policy search, similar cases
    A->>C: PUT dossier (client credentials, role agent)
    U->>C: POST decision: approve or reject (role analyst only)
    C->>K: case.decided
    K->>A: decision
    A->>A: add the decided case to case memory
```

Contracts: [api/case-api.openapi.yaml](api/case-api.openapi.yaml) (REST) and [api/events.md](api/events.md)
(Kafka topics, keys, payloads).

**Stack:** Go · Kafka (KRaft, franz-go) · ClickHouse · Redis · PostgreSQL + pgvector · Keycloak · Python ·
LangGraph · Claude · Ollama · React + Vite · Prometheus · Grafana · Langfuse · Docker · Kubernetes (kind, Helm) ·
Terraform · GitHub Actions

## Start in 5 minutes

Requires Docker with Compose v2, Go 1.26+, [uv](https://docs.astral.sh/uv/), `make` and about 7 GB of free RAM
(the agent's local Ollama with `bge-m3` needs about 2 GB more; the terminal demo below also uses `jq`).

```bash
git clone https://github.com/undndnwnkk/antifraud-copilot.git && cd antifraud-copilot
cp .env.example .env               # development defaults; put ANTHROPIC_API_KEY here for the agent
make up migrate                    # Kafka, ClickHouse, Redis, Postgres, Keycloak; schemas; Kafka topics
make app-up                        # ingest, scoring, case-api, gateway (:8080) and the analyst UI (:5173)
make gen GEN_ARGS="--sink kafka"   # 63,793 payments → Kafka → ClickHouse; 1,229 alerts → 1,229 cases
```

Open http://localhost:5173 and sign in as `analyst` (password `analyst`, from `.env`); `auditor` can only read.
`make smoke` checks every piece of infra and the gateway's JWT handling.

**How long it takes.** These are steps measured in CI on fresh GitHub runners, summed, not one timed start. In the
fastest of four runs on `main`, pulling and starting the infra took 68 s, the migrations 37 s (goose is built
first), and building every service image 73 s in a parallel job: 178 s. The slowest took 237 s. So expect 3 to 4
minutes, plus starting the services and installing the generator's dependencies, which were not measured. On this laptop with the images present, `make up`, `migrate`, `app-up` and `gen` took
29 s, 0 s, 17 s and 2 s.

**For the agent** you also need:

- an Anthropic API key in `.env`;
- a local [Ollama](https://ollama.com) with the embedding model: `ollama pull bge-m3`, then `make index-knowledge`.

Then `make worker` takes investigation requests. Each one costs about $0.08, and a run stops after
`AGENT_WORKER_MAX_INVESTIGATIONS` (default 10).

## Demo

![Queue of cases in review with the agent's suggestion and risk](docs/images/queue.png)

*The 12 eval cases in review, with the dossiers from the recorded run.*

1. **Pick a case.** In the UI, the *New* tab lists the cases scoring raised. Open case `5db29b89`: an
   `amount_spike` at 01:01 UTC on 2026-11-25, one of the account takeover episodes in the eval set.
2. **Ask the agent.** Press *Ask the agent to investigate*. case-api queues the case and writes
   `case.investigation_requested` to its outbox; the relay publishes it to Kafka.
3. **The agent investigates.** `make worker` picks the request up. It reads the case from case-api with its own
   Keycloak token, runs its tools (SQL as `agent_ro`, policy search) and stores the dossier. The page refreshes
   while the case is queued.
4. **Read the dossier.** Recorded run on 2026-12-18 (Claude Opus 5.5): `likely_fraud`, scenario `ato`, risk 92,
   in 3 steps and 6 tool calls, 21.7 s and $0.072; 25.6 s from the click to the dossier. The agent's summary, shortened:

   > a device never seen before made 4 approved MCC 6051 (crypto / quasi-cash) purchases within 24 minutes, the
   > alert payment is about 18 times the client's 30-day average check

   Each claim has a ref (E1…E5). Clicking it opens the query result behind the claim, with the payments it names
   highlighted.
5. **Decide.** Type a comment, press *Reject* and confirm. Only the `analyst` role can do this; tokens of the
   agent are refused even if someone adds `analyst` to them. case-api emits `case.decided`, and the worker adds
   the decided case to case memory, where future investigations of other clients can find it.

The same steps from a terminal (tokens live 5 minutes):

```bash
TOKEN=$(curl -s -d grant_type=password -d client_id=antifraud-dev -d username=analyst -d password=analyst \
  http://localhost:8180/realms/antifraud/protocol/openid-connect/token | jq -r .access_token)
curl -s -H "Authorization: Bearer $TOKEN" "http://localhost:8080/api/cases?status=new&limit=5"
curl -s -X POST -H "Authorization: Bearer $TOKEN" http://localhost:8080/api/cases/<id>/investigate
make worker
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"action":"reject","comment":"client confirmed"}' http://localhost:8080/api/cases/<id>/decision
```

## Measurements

All numbers are from real runs; the dates, setups and caveats are in [docs/PROGRESS.md](docs/PROGRESS.md). The
machine is a laptop with a Ryzen 5 7535HS, 15 GB of RAM and an integrated GPU
([docs/benchmarks.md](docs/benchmarks.md)).

**AI agent, 12 cases labelled from ground truth** (6 fraud episodes, 6 alerts of clients without fraud):

| metric | Claude Opus 5.5 | qwen3:8b, no thinking (Ollama) |
|---|---|---|
| completed with a dossier | 12 of 12 | 5 of 12 |
| strict accuracy (fraud → likely_fraud, legit → likely_legit) | 0.92 | 0.25 |
| fraud caught | 1.00 | 0.00 |
| legit cleared | 0.83 | 0.50 |
| scenario accuracy | 1.00 | 0.17 |
| evidence recall (episode payments cited) | 1.00 | 0.06 |
| median / max seconds per case | 18.4 / 31.5 | 501 / 1237 |
| cost, 12 cases | $0.98 | — |

This is a small set and one run: one case is 8 points of accuracy. All 12 alerts come from the `amount_spike` rule,
so the agent is not evaluated on `burst` and `new_device_at_night` yet.

The recording is replayed in CI without an API key. The agent's six SQL tools take 4–10 ms median per query on a
merged table of 1,011,939 payments, 5–27 ms right after loading ([benchmarks](docs/benchmarks.md)). The retrieval eval of the policy search gives recall@3 1.00
and MRR 0.96 on 24 queries (8 of them in Russian); a query takes 209 ms median, including the embedding on CPU.

**Pipeline through Kafka** (seed 42, 63,793 payments, one instance of each service):

| step | result |
|---|---|
| ingest | all 63,793 stored, about 11,400 payments/s after the first batch |
| ingest, whole topic replayed | 0 inserted, 63,793 recognised as duplicates |
| scoring | about 31,400 payments/s after the first batch |
| scoring vs the generator's offline detector | 1,229 vs 1,229 alerts, 0 missing, 0 extra; a second seeded set: 248 of 248 |
| case-api | 1,229 alerts → 1,229 cases |

The rules are simple and noisy: they catch 9 of the 10 fraud episodes, but only 41 of the 1,229 alerts (3.3%) are
on fraud payments. Telling them apart is what the agent and the analyst are for.

**Deploy:**

- The Go images are 18–28 MB.
- The kind node with the five services, control plane included, used 751 MiB.
- CI runs Go, Python and UI checks, the Helm chart, Terraform, every image build, and the integration tests with
  smoke on the compose infra.

## Design notes

- **Idempotent consumers on at-least-once delivery:**
  - ingest looks up the batch's payment ids before inserting;
  - scoring stores each payment's result in Redis inside the same Lua script that updates the counters;
  - case-api creates cases `ON CONFLICT DO NOTHING`, with UUIDv5 alert ids.

  Offsets are committed only after the work, so a redelivery adds no duplicates. Bad records go to a DLQ with
  their origin. While Redis refuses writes (out of memory, a read-only replica), scoring retries the batch. A payment
  whose own state in Redis is broken is logged and skipped, so its alert is lost.
- **Transactional outbox:** every case change and its event are written in one Postgres transaction; a relay
  publishes the events. A Postgres advisory lock lets one relay work at a time, so the events of a case keep their
  order with several replicas.
- **Least privilege:**
  - the agent reads ClickHouse as `agent_ro` (readonly profile, quota, no access to the ground-truth database);
  - ingest, case-api and the knowledge base each have their own users;
  - in Kubernetes every pod has a read-only root filesystem, no capabilities and only its own secrets;
  - in Kubernetes, a NetworkPolicy lets only the gateway and the agent reach case-api.
- **People decide:**
  - the agent's dossier is a suggestion, and its schema has no decision field;
  - the analyst role decides; the agent's token can only read cases and attach dossiers;
  - the LLM budget is capped per worker run and survives container restarts.
- **Evidence is checked:** every claim in a dossier must cite the ref of a real tool result. Cited payment ids
  must appear in that result (the alert payment may be cited with any result), and at least one cited result must
  be the client's own data and not empty.

## Run it differently

- **Services on the host** instead of `make app-up`, each in its own terminal: `make run-ingest`,
  `make run-scoring`, `make run-case-api`, `make run-gateway`, `make ui-dev`.
- **Kubernetes (kind):** `make k8s-tools` installs pinned kind, kubectl, helm and terraform into `.tools/`.
  `make kind-deploy` then:
  1. builds the images;
  2. creates the cluster and namespace with Terraform (joined to the compose network);
  3. loads the images and creates the Secret from `.env`;
  4. installs the Helm chart.

  The gateway and the UI get the same localhost ports. The agent has 0 replicas by default:
  `make helm-deploy HELM_ARGS="--set services.agent.replicas=1"`. `make kind-down` deletes the cluster.
- **Observability:** `make obs-up` starts Prometheus, Pushgateway, Grafana (:3001, an agent dashboard) and a
  self-hosted Langfuse (:3000) for traces of each investigation (see [agent/README.md](agent/README.md)).
- **Evals:** `make eval-replay` replays the recorded run without services. Live runs: `agent eval-run`.

## Ports

| Service           | Host port   | Notes                                           |
|-------------------|-------------|-------------------------------------------------|
| analyst UI        | 5173        | `make app-up` (nginx) or `make ui-dev` (Vite)   |
| gateway           | 8080        | `/api/*` for the UI, JWT checked                |
| ingest / scoring  | 8081 / 8082 | `/healthz` (when run on the host)               |
| case-api          | 8083        | REST, JWT checked                               |
| Kafka             | 9092        | from containers: `kafka:29092`                  |
| ClickHouse        | 8123 / 9000 | HTTP / native                                   |
| Redis             | 6379        | password auth                                   |
| Postgres          | 5433        | DBs `cases`, `keycloak`, `knowledge` (pgvector) |
| Keycloak          | 8180        | realm `antifraud`, admin console                |
| Grafana / Langfuse | 3001 / 3000 | `make obs-up`                                 |

All ports are bound to `127.0.0.1` and configurable in `.env` (`make app-up` uses `GATEWAY_PORT`, `CASE_API_PORT`
and `UI_PORT`; the UI image is built for the gateway and Keycloak URLs in `VITE_*`).

## Repository

| path | what |
|---|---|
| `cmd/`, `internal/` | Go services (ingest, scoring, case-api, gateway) and shared packages |
| `agent/` | the AI agent: tools, tool loop, LangGraph review, RAG, evals, worker ([README](agent/README.md)) |
| `generator/` | synthetic payments with fraud scenarios and ground truth ([README](generator/README.md)) |
| `ui/` | analyst UI (React, Vite, oidc-client-ts) |
| `migrations/` | goose migrations for ClickHouse, the knowledge base and cases |
| `deploy/` | compose, ClickHouse users, Keycloak realm, Dockerfiles, Helm chart, Terraform |
| `api/` | REST and event contracts |
| `docs/` | progress and measurements, benchmarks, screenshots |

Upgrading an older local setup: if the volumes are from before phase 6, run `make up cases-db migrate`. After
changing database credentials in `.env`, run `make clean && make up && make migrate`; this deletes the volumes.
Commands: `make help`. Conventions for contributors and AI assistants: [CLAUDE.md](CLAUDE.md).

## Status

- ✅ 0 Repo skeleton, compose infra, smoke test
- ✅ 1 Synthetic payments generator with fraud scenarios and ground truth
- ✅ 2 ClickHouse schema, `client_daily`, read-only `agent_ro`, agent query catalog
- ✅ 3 AI agent: typed tools, tool loop with streaming, checked dossier, LangGraph review, MCP server
- ✅ 4 RAG: policies and typologies in pgvector, `bge-m3`, policy and similar-case search
- ✅ 5 Evals from ground truth with recording and replay in CI, Claude vs a local model, observability
- ✅ 6 Go services, Kafka pipeline, outbox, Keycloak, agent worker on case-api
- ✅ 7 Analyst UI with Keycloak PKCE
- ✅ 8 Images, Helm, kind via Terraform, GitHub Actions
- ✅ 9 This README, demo, measurements
- ✅ 10 Review of the whole project: 17 pull requests, most with a regression test

What was simplified and what is left: [docs/PROGRESS.md](docs/PROGRESS.md).

## License

[MIT](LICENSE)
