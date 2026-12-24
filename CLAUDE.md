# CLAUDE.md

Brief for AI assistants working in this repo. What the project is, architecture, quick start and ports: [README.md](README.md).

## Repo layout

- `cmd/<service>/` — `main.go` per Go service (`gateway`, `ingest`, `scoring`, `case-api`): config, wiring, run. Keep it thin.
- `internal/<service>/` — business logic of each service (`caseapi`, `gateway`, `ingest`, `scoring`).
- `internal/platform/` — shared building blocks: `health` (`/healthz`), `httpserver` (PORT config, graceful shutdown, access log), `logging` (slog JSON), `envconfig` (typed env reader that collects all errors), `kafka` (franz-go consumer loop with manual commits, producer, DLQ, topic names), `retry` (backoff until ctx ends), `auth` (Keycloak JWT via JWKS, realm roles, middleware; `authtest` signs test tokens), `testenv` (loads `.env` in integration tests).
- `internal/payment/` — the payment event contract and its validation, shared by ingest and scoring.
- `internal/e2e/` — integration tests across services (real Keycloak tokens through gateway and case-api).
- `agent/` — Python AI agent (LangGraph + Claude Agent SDK) that investigates cases: `config.py` (settings from env), `ch.py` (ClickHouse as `agent_ro`), `llm/` (`LLMProvider` protocol, provider-neutral types, Anthropic and Ollama providers, `make_provider`), `tools/`, `loop.py`, `graph.py`, `rag/`, `evals/`, `observability/`.
- `agent/queries/` — the agent's read-only SQL catalog, one query per file, future agent tools; rules and benchmark in its README.
- `generator/` — Python generator of synthetic payments.
- `ui/` — analyst UI: React + Vite + TypeScript, `oidc-client-ts` for Keycloak (Auth Code + PKCE), talks only to the gateway (`src/api.ts`).
- `api/` — API contracts: `case-api.openapi.yaml` (REST, also what the gateway exposes) and `events.md` (Kafka topics, keys, payloads).
- `deploy/compose/` — local infra (docker compose) and Postgres init scripts.
- `deploy/docker/go.Dockerfile` — one multi-stage Dockerfile for every Go service (`--build-arg SERVICE=...`); `agent/Dockerfile`, `ui/Dockerfile` (+ `ui/nginx.conf`) for the others.
- `deploy/helm/antifraud/` — Helm chart of the services; one Deployment template ranges over `values.services`.
- `deploy/terraform/` — kind cluster, compose network join and namespace (with a ResourceQuota).
- `deploy/clickhouse/users.d/` — ClickHouse users from config: `agent.xml` defines the agent's read-only `agent_ro`, `ingest.xml` the ingest service's writer.
- `deploy/keycloak/antifraud-realm.json` — realm imported by Keycloak on its first start; `${VAR}` placeholders are filled from the container env.
- `migrations/clickhouse/` — goose SQL migrations for ClickHouse (`make migrate-*`).
- `migrations/knowledge/` — goose SQL migrations for the agent's pgvector `knowledge` database (`make migrate-knowledge*`).
- `migrations/cases/` — goose SQL migrations for case-api's Postgres `cases` database (`make migrate-cases*`).
- `agent/knowledge/` — Markdown policies and fraud typologies the agent searches (RAG); `agent/evals/` — labelled eval sets.
- `scripts/` — dev scripts (`smoke.sh`, `deploy_test.sh`).
- `docs/` — design notes.
- `bin/`, `.tools/` — build output and pinned tools, gitignored.

## Commands

```bash
cp .env.example .env       # once, before anything else
make build                 # all services into bin/; one service: make build-gateway
make run-gateway           # run locally; other port: PORT=9000 make run-gateway
make test                  # extra flags: GOTESTARGS="-race -v" make test
make test-integration      # Go tests tagged integration, against running infra; needs make up migrate
make lint                  # golangci-lint (pinned in .tools/); make lint-fix, make fmt
make up                    # infra, waits for healthy, creates Kafka topics (make topics); make down / ps / logs S=kafka
make smoke                 # end-to-end check of infra + gateway, needs make up
make clean                 # stops infra and DELETES its volumes
make py-lint py-test       # Python, every project in PY_DIRS (generator, agent): ruff + mypy, pytest
make py-fmt                # Python: ruff --fix + ruff format
make py-test-integration   # Python tests marked integration, needs make up, make migrate, make gen and Ollama with bge-m3; OLLAMA=0 skips the tests that embed
make py-test-llm           # agent end to end against the real LLM, costs money; needs ANTHROPIC_API_KEY too
make gen                   # generate payments into ClickHouse, needs make up; GEN_ARGS="--seed 7 --dry-run"
make gen GEN_ARGS="--sink kafka"   # same payments through Kafka; needs ingest (and scoring, case-api) running
make worker                # agent worker on case-api: investigates queued cases, costs LLM tokens
make migrate               # apply pending ClickHouse, knowledge and cases migrations, needs make up; make migrate-status / migrate-down (ClickHouse), migrate-knowledge-*, migrate-cases-*
make knowledge-db          # create the knowledge database and roles in an existing Postgres volume (safe to rerun)
make cases-db              # create the case_api role in an existing Postgres volume (safe to rerun)
make index-knowledge       # embed agent/knowledge/*.md into pgvector; needs ollama serve and ollama pull bge-m3
make eval-replay           # replay the recorded agent eval run, no services; live runs: agent eval-run (see agent/README.md)
make ui-install ui-dev     # analyst UI on :5173 (npm ci, Vite); make ui-lint ui-test ui-build
make app-up                # all services and the UI in Docker (deploy/compose/app.yml) next to make up; make app-down
make images                # build every service image (antifraud/<name>:dev); one: make image-gateway, image-agent, image-ui
make k8s-tools             # pinned kind, kubectl, helm, terraform into .tools/
make kind-deploy           # images + Terraform cluster + kind load + Secret from .env + helm upgrade --install; make kind-down
make helm-lint deploy-test tf-check   # what CI checks for the chart, the deploy targets and Terraform
make obs-up                # Prometheus, Pushgateway, Grafana :3001, Langfuse :3000 (~3 GB RAM); make obs-down
make migrate-create NAME=add_merchants   # new goose SQL migration in migrations/clickhouse/
```

## Conventions

- **Money:** `int64` in kopecks (minor units). Never `float32`/`float64` for amounts, not even in tests or JSON.
- **Errors:** wrap with context: `fmt.Errorf("load case %d: %w", id, err)`. Compare with `errors.Is` / `errors.As`, not `==`.
- **Logging:** `log/slog` only, key-value pairs (`log.Info("case created", "case_id", id)`); no `fmt.Println` or `log.Printf`. Logger comes from `internal/platform/logging`.
- **Context:** `ctx context.Context` is the first argument of anything that does I/O or may block. Pass the caller's ctx down; don't create `context.Background()` inside handlers.
- **Imports:** goimports groups this module last (`github.com/undndnwnkk/antifraud-copilot/...`); `make fmt` does it.
- **Comments:** none in code, docstrings included: names and tests carry the meaning, docs go to `README.md`, `docs/` or this file. Tool directives stay (`# fmt: skip`, `# shellcheck`, `//nolint`, `-- +goose`, `## help` in the Makefile).
- **Commits:** Conventional Commits `type(scope): summary` (`feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `ci`). One logical change per commit. No `Co-Authored-By` or other AI attribution.

## Python

- **Tooling:** `uv` only, no pip/poetry. One uv project per component (`generator/`, `agent/`), each with its own `pyproject.toml`, `uv.lock` (committed) and `.python-version`. Make targets use `uv run --directory <dir> ...`; no venv activation needed. Template for a new component: copy `generator/`.
- **Layout:** src-layout (`src/<package>/`); the package is installed into `.venv`, so import it by name (`from generator import ...`), never via `src.` or relative paths to files.
- **Python:** 3.12+ (`requires-python`, ruff `target-version`, mypy `python_version`).
- **Lint & types:** ruff rules `E,F,I,B,UP`; `mypy --strict`. Type hints on every function, tests included.
- **Models:** pydantic for data models (events, configs, DTOs), not dicts or bare dataclasses.
- **Money:** `int` in kopecks, same as Go. Never `float` for amounts, not even in tests or JSON.
- **Dependencies:** add only when used (`uv add <pkg>`, dev: `uv add --dev <pkg>`).

## UI

- **Stack:** React 19, Vite, TypeScript strict (`noUncheckedIndexedAccess`), ESLint with `typescript-eslint` strict and the React hooks rules, Vitest + Testing Library. npm with a committed `package-lock.json`; exact versions. TypeScript stays on 6.x until `typescript-eslint` supports 7.
- **Auth:** `oidc-client-ts` against realm `antifraud`, client `analyst-ui` (public, PKCE S256, redirect back to the origin). The user and the PKCE state live in `sessionStorage`; tokens renew with the refresh token through one shared call (`renew` in `auth.ts`, the library's own renewal is off): a minute before expiry, on a click after sleep, and after a reload. Only a refusal from Keycloak ends the session; no answer does not. A 401 from the gateway signs the user out; a Keycloak error on the callback is shown on the sign-in screen. Roles shown in the UI come from the gateway's `GET /api/me`; the UI only hides what the server would refuse anyway.
- **Settings:** `VITE_API_URL`, `VITE_OIDC_AUTHORITY`, `VITE_OIDC_CLIENT_ID`, read from the repo's `.env` (`envDir: ".."`). Everything `VITE_*` ends up in the browser bundle: never a secret.
- **Money:** amounts arrive as integer kopecks; `formatKopecks` formats them with `BigInt`, never with float division. Columns named `*_kopecks` in tool results are formatted that way.
- **Data loading:** in `useEffect` with an `active` flag and a `version` counter to reload, not by calling a state-setting function from the effect (the React hooks lint rule refuses that).

## ClickHouse

- **Databases.** `antifraud` holds what the agent may read: `payments` (partitioned by month, `ORDER BY (client_id, ts)`) and `client_daily`, daily spending per client filled by the materialized view `client_daily_mv`. `antifraud_truth` holds `fraud_labels`, the answers for evals and tests; it is a separate database so that a grant on `antifraud.*` can never reveal them. `default` holds goose's `goose_db_version`.
- **Migrations.** Schema lives only in `migrations/clickhouse/`, applied by goose: `make migrate`, `make migrate-status`, `make migrate-down`. Add a change with `make migrate-create NAME=...`, which takes the next number; never edit a migration that has been applied anywhere, write a new one. ClickHouse has no transactional DDL, so use `CREATE ... IF NOT EXISTS` and `DROP ... IF EXISTS`, which keeps a half-applied migration safe to rerun. Database names come from env via `-- +goose ENVSUB ON` (`${CLICKHOUSE_DB}`, `${CLICKHOUSE_TRUTH_DB}`), so integration tests apply the same files to scratch databases. goose connects to `default` and keeps its version table there, outside `antifraud`.
- **Materialized views** see only rows inserted after they exist, there is no backfill: after a migration adds one, run `make gen`. `TRUNCATE` of the source table does not reach the target, so the generator empties `client_daily` itself. Read `client_daily` with `GROUP BY client_id, day` and `-Merge`; average check is `sum_kopecks / approved_cnt`; `day` is the UTC date.
- **Agent user.** The agent connects as `agent_ro` (`CH_AGENT_USER`, `CH_AGENT_PASSWORD`): profile `agent_profile` with `readonly = 1` (no writes, no `SET`), `max_execution_time = 5`, `max_result_rows = 10000`, `max_memory_usage` ~500 MB, `SELECT` on `antifraud.*` only, and quota `agent_quota` (per minute: 300 queries, 50 errors, 300k result rows, 100M read rows, 60 s of execution; per hour: 5000 queries, the rest ten times the minute). Limits per investigation live in the agent (`AGENT_MAX_TOOL_CALLS`). It is defined in `deploy/clickhouse/users.d/agent.xml`, not in a migration, because users are server-wide while migrations run per database. Its password comes from the container env via `from_env`; after changing it run `make down && make up`. Other edits of the XML are reloaded by ClickHouse within seconds. Compose mounts that one file, not the whole `users.d/`, since the image writes `default-user.xml` there at startup.
- **Ingest user.** The ingest service writes as `ingest` (`CH_INGEST_USER`, `CH_INGEST_PASSWORD`, `deploy/clickhouse/users.d/ingest.xml`): `SELECT, INSERT` on `antifraud.payments` only. `SELECT` is needed because the insert feeds `client_daily_mv`, which reads the new rows as the inserting user.
- **Agent queries** live in `agent/queries/*.sql`, one query per file, each an agent tool (`agent/src/agent/tools/catalog.py`): ClickHouse parameters `{name:Type}` only, a `client_id` filter, a fixed `LIMIT`, no database prefix. Rules and timings: `agent/queries/README.md`; tests: `agent/tests/test_agent_queries.py`.
- **Benchmarks:** `docs/benchmarks.md`.

## Deploy

- **Images:** non-root (Go: distroless `65532`, agent `10001`, UI nginx-unprivileged `101`; numeric, so `runAsNonRoot` can verify it), `HEALTHCHECK` in each (Go binaries answer `<binary> healthcheck`, the worker's heartbeat file, nginx `/healthz`), no secrets: everything comes from env at run time. UI settings (`VITE_*`) are baked in at build time through build args; the build writes nginx's `security-headers.inc` from the same settings (`ui/src/securityHeaders.ts`), so the CSP allows exactly the URLs the bundle calls.
- **Chart:** every pod runs with `runAsNonRoot`, `readOnlyRootFilesystem`, no privilege escalation, all capabilities dropped, seccomp `RuntimeDefault`, no service account token, requests and limits; writable `emptyDir` only where needed (`/tmp`, the worker's `/data`). Secrets come from the Secret `antifraud-secrets` (`make k8s-secrets` builds it from `.env`); each service gets only its keys (`secretEnv`). NetworkPolicy: deny ingress by default, gateway and UI open, case-api only from gateway and the agent. The namespace enforces Pod Security `restricted`.
- **kind and the infra:** the cluster joins the compose network (`antifraud_default`), so `values.yaml` uses compose names and container ports (`postgres:5432`, `kafka:29092`). Services fetch JWKS from `keycloak:8080` while tokens keep `iss` `http://localhost:8180/realms/antifraud`. NodePorts 30080 (gateway) and 30173 (UI) are mapped to host 8080 and 5173.
- **Agent in the cluster:** 0 replicas by default (LLM cost); it has no route to the host's Ollama, so knowledge search fails as a tool error there. Its spend limit is counted in `AGENT_WORKER_BUDGET_FILE` on the pod volume, so a restarted container does not get a fresh budget; out of budget it idles. Every `make helm-deploy` rolls the pods (annotation `antifraud/rollout`), because image tags stay `dev`.

## Kafka and the Go services

- **Topics** (`make topics`): `payments` (6 partitions), `alerts` (3), `case-events` (3), `payments.dlq`, `alerts.dlq`. Payloads and keys: `api/events.md`. Keys are `client_id` for payments and alerts, `case_id` for case events: per-key order is what scoring's rules and the agent rely on.
- **Delivery is at least once everywhere**, so every consumer is idempotent: ingest looks up the batch's ids in ClickHouse (primary key prefix `client_id`) before inserting; scoring stores each payment's result in Redis (`scoring:{client}:seen:<payment>`) and returns it on redelivery without counting twice; case-api inserts cases `ON CONFLICT DO NOTHING` (the alert id, UUIDv5 of payment id and rule, is the case id). Offsets are committed after the work, never before (`kafka.Consume`).
- **Bad records** go to the topic's DLQ unchanged with `dlq-*` headers (cut only when too large to copy, see `api/events.md`); transient failures (ClickHouse, Redis, Postgres down) are retried with backoff until shutdown, and the batch is not committed.
- **Scoring rules** must stay identical to `generator/src/generator/alerts.py` (`amount_spike`, `new_device_at_night`, `burst`): the generator's offline alerts are the reference, and a Kafka run must reproduce them exactly.
- **case-api** owns the `cases` database: tables `cases`, `investigations`, `decisions`, `outbox`. Every state change writes its event to `outbox` in the same transaction; the relay publishes it (`FOR UPDATE SKIP LOCKED`) with header `event-id`. It connects as `CASE_API_DB_USER` (`SELECT, INSERT, UPDATE`, decisions insert-only); migrations run as `POSTGRES_USER`.
- **Statuses:** `new` → `queued` (analyst asked, or `AUTO_INVESTIGATE=true`) → `in_review` (dossier attached) → `approved` / `rejected` (analyst). A dossier is taken only while the case is `queued`, so it cannot change under an analyst's review. An analyst may decide from any open status, with or without a dossier; the UI sends the `updated_at` it showed (`seen_updated_at`) and gets 409 if the case changed since. Only the `analyst` role can decide, and never a token that also carries `agent`; the `agent` role can only read and attach dossiers. The worker investigates only `queued` cases.
- **One relay at a time.** Each case-api replica runs a relay, but `PublishBatch` first takes a Postgres advisory lock for its transaction; the others skip their turn. So the events of one case stay in order with several replicas and while a deploy runs the old and the new pod together.

## Auth (Keycloak)

- Realm `antifraud` from `deploy/keycloak/antifraud-realm.json`, imported only when the realm does not exist yet. Realm roles: `analyst`, `auditor`, `agent`. Clients: `analyst-ui` (public, Auth Code + PKCE S256), `antifraud-agent` (confidential, service account with role `agent`, secret `AGENT_CLIENT_SECRET`), `antifraud-dev` (password grant for local scripts and tests only).
- Access tokens carry `aud: antifraud-api` (audience mapper on each client) and `iss` fixed by `KC_HOSTNAME` to `http://localhost:8180/realms/antifraud`, also for calls from inside Docker. Services check signature (RS256 via JWKS), `iss`, `aud`, `exp`; roles come from `realm_access.roles`.
- The gateway passes only the analyst calls (`GET /api/cases`, `GET /api/cases/{id}`, `POST .../investigate`, `POST .../decision`, `GET /api/me`) and only for `analyst` or `auditor`; case-api checks the token and roles again.

## Knowledge base (pgvector)

- **Database.** `knowledge` in the shared Postgres (image `pgvector/pgvector`), separate from `cases` (case-api) and `keycloak`. Owner `KNOWLEDGE_DB_USER` runs migrations and indexing; the agent searches as `KNOWLEDGE_RO_USER` (`SELECT` only) and writes case memory after a decision as `KNOWLEDGE_MEMORY_USER` (`SELECT, INSERT, UPDATE` on `case_memory` only). Created by `deploy/compose/postgres/init/02-create-knowledge-db.sh` on an empty volume, or by `make knowledge-db` on an existing one. Schema only in `migrations/knowledge/` (`-- +goose ENVSUB ON` for the roles' grants).
- **Embeddings.** `bge-m3` through a local Ollama, 1024 dimensions; the column is `vector(1024)`, so changing the model means a new migration and a full reindex. Integration tests need Ollama running with the model pulled.
- **Case memory** holds only analyst-decided cases (dossier summary + decision); searches exclude the current client. Never put `antifraud_truth` labels there: evals would leak answers into the agent's context.
- **Evidence.** Knowledge results carry `source = "knowledge"`; a dossier must cite at least one result with the client's own data.

## Evals

- `agent/evals/cases.jsonl` is built from ground truth by `agent eval-build`, which reads `antifraud_truth` with the owner credentials; the agent never does. Rebuild it only together with new recordings.
- Recordings in `agent/evals/runs/` are replayed by a unit test and by CI; after changing the loop, tools, prompt or dossier rules, re-record (costs API money for Claude) or expect the replay to fail where behaviour changed.
- Live runs against Claude cost money: ask before `agent eval-run --provider anthropic` or `make py-test-llm`.

## Never

- Commit `.env`. New settings go to `.env.example` with a safe default, and are read from env in code.
- Touch another owner's DB schema: `cases` belongs to case-api, `keycloak` to Keycloak. Only change tables of the service you work on, via its migrations.
- Give the agent write access to ClickHouse: its tools are read-only SQL.
- Build agent SQL from strings: queries live in `agent/queries/*.sql` with ClickHouse parameters `{name:Type}`, filter by `client_id`, and end in a `LIMIT`.
- Give the agent access to the `antifraud_truth` database: fraud labels live there for evals only; grant it `antifraud` alone.
- Let the agent write to the knowledge base during an investigation: it searches as the read-only role; only indexing and the post-decision `remember_case` step write.
- Let code approve or reject a case. Only a human analyst decides; the agent and scoring only suggest.

## Gotchas

- Do not set `PORT` in `.env`: every Go service reads it, they would all bind the same port. Defaults: gateway 8080, ingest 8081, scoring 8082, case-api 8083.
- Postgres listens on host port **5433**, not 5432.
- Keycloak access tokens live 5 minutes: scripts must fetch a new one, not reuse an old one.
- Changing a value substituted into the realm (`AGENT_CLIENT_SECRET`, demo passwords) after the first start does nothing: the realm is already imported. Change it in the admin console or start clean (`make clean`).
- `make gen GEN_ARGS="--sink kafka"` empties `payments`, `client_daily` and the labels first, like the ClickHouse sink; ingest then fills `payments` from Kafka. Scoring state in Redis is not reset: the same seed gives the same payment ids and the same alerts, but a different seed or client count is scored on top of the old history. For a clean run stop the services, wait until ingest has drained the topic, then delete the Redis keys `scoring:*`, the consumer groups and the cases (`make clean` resets everything).
- Realm client `antifraud-dev` allows the password grant for every user: it exists for local scripts and tests and must be deleted from any realm that is not local.
- Kafka: from the host use `localhost:9092`; from containers `kafka:29092`.
- The Postgres init scripts (`deploy/compose/postgres/init/`) run only on an empty volume. After changing DB credentials or init SQL: `make clean && make up && make migrate`.

## How to verify changes

```bash
make lint test smoke       # smoke needs make up first
make test-integration      # Go services against real Kafka, ClickHouse, Redis, Postgres, Keycloak
make ui-lint ui-test       # when ui/ changed
make helm-lint tf-check    # when deploy/ changed
```

All of them must pass before you call a change done.
