# CLAUDE.md

Brief for AI assistants working in this repo. What the project is, architecture, quick start and ports: [README.md](README.md).

## Repo layout

- `cmd/<service>/` — `main.go` per Go service (`gateway`, `ingest`, `scoring`, `case-api`): config, wiring, run. Keep it thin.
- `internal/<service>/` — business logic of each service (`caseapi`, `gateway`, `ingest`, `scoring`).
- `internal/platform/` — shared building blocks: `health` (`/healthz`), `httpserver` (PORT config, graceful shutdown), `logging` (slog JSON).
- `agent/` — Python AI agent (LangGraph + Claude Agent SDK) that investigates cases: `config.py` (settings from env), `ch.py` (ClickHouse as `agent_ro`), `llm/` (`LLMProvider` protocol, provider-neutral types, Anthropic and Ollama providers, `make_provider`), `tools/`, `loop.py`, `graph.py`, `rag/`, `evals/`, `observability/`.
- `agent/queries/` — the agent's read-only SQL catalog, one query per file, future agent tools; rules and benchmark in its README.
- `generator/` — Python generator of synthetic payments.
- `api/` — API contracts.
- `deploy/compose/` — local infra (docker compose) and Postgres init scripts.
- `deploy/clickhouse/users.d/` — ClickHouse users from config: `agent.xml` defines the agent's read-only `agent_ro`.
- `migrations/clickhouse/` — goose SQL migrations for ClickHouse (`make migrate-*`).
- `migrations/knowledge/` — goose SQL migrations for the agent's pgvector `knowledge` database (`make migrate-knowledge*`).
- `agent/knowledge/` — Markdown policies and fraud typologies the agent searches (RAG); `agent/evals/` — labelled eval sets.
- `scripts/` — dev scripts (`smoke.sh`).
- `docs/` — design notes.
- `bin/`, `.tools/` — build output and pinned tools, gitignored.

## Commands

```bash
cp .env.example .env       # once, before anything else
make build                 # all services into bin/; one service: make build-gateway
make run-gateway           # run locally; other port: PORT=9000 make run-gateway
make test                  # extra flags: GOTESTARGS="-race -v" make test
make lint                  # golangci-lint (pinned in .tools/); make lint-fix, make fmt
make up                    # infra, waits for healthy; make down / ps / logs S=kafka
make smoke                 # end-to-end check of infra + gateway, needs make up
make clean                 # stops infra and DELETES its volumes
make py-lint py-test       # Python, every project in PY_DIRS (generator, agent): ruff + mypy, pytest
make py-fmt                # Python: ruff --fix + ruff format
make py-test-integration   # Python tests marked integration, needs make up, make migrate and make gen
make py-test-llm           # agent end to end against the real LLM, costs money; needs ANTHROPIC_API_KEY too
make gen                   # generate payments into ClickHouse, needs make up; GEN_ARGS="--seed 7 --dry-run"
make migrate               # apply pending ClickHouse and knowledge migrations, needs make up; make migrate-status / migrate-down (ClickHouse), migrate-knowledge-status / migrate-knowledge-down
make knowledge-db          # create the knowledge database and roles in an existing Postgres volume (safe to rerun)
make index-knowledge       # embed agent/knowledge/*.md into pgvector; needs ollama serve and ollama pull bge-m3
make eval-replay           # replay the recorded agent eval run, no services; live runs: agent eval-run (see agent/README.md)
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

## ClickHouse

- **Databases.** `antifraud` holds what the agent may read: `payments` (partitioned by month, `ORDER BY (client_id, ts)`) and `client_daily`, daily spending per client filled by the materialized view `client_daily_mv`. `antifraud_truth` holds `fraud_labels`, the answers for evals and tests; it is a separate database so that a grant on `antifraud.*` can never reveal them. `default` holds goose's `goose_db_version`.
- **Migrations.** Schema lives only in `migrations/clickhouse/`, applied by goose: `make migrate`, `make migrate-status`, `make migrate-down`. Add a change with `make migrate-create NAME=...`, which takes the next number; never edit a migration that has been applied anywhere, write a new one. ClickHouse has no transactional DDL, so use `CREATE ... IF NOT EXISTS` and `DROP ... IF EXISTS`, which keeps a half-applied migration safe to rerun. Database names come from env via `-- +goose ENVSUB ON` (`${CLICKHOUSE_DB}`, `${CLICKHOUSE_TRUTH_DB}`), so integration tests apply the same files to scratch databases. goose connects to `default` and keeps its version table there, outside `antifraud`.
- **Materialized views** see only rows inserted after they exist, there is no backfill: after a migration adds one, run `make gen`. `TRUNCATE` of the source table does not reach the target, so the generator empties `client_daily` itself. Read `client_daily` with `GROUP BY client_id, day` and `-Merge`; average check is `sum_kopecks / approved_cnt`; `day` is the UTC date.
- **Agent user.** The agent connects as `agent_ro` (`CH_AGENT_USER`, `CH_AGENT_PASSWORD`): profile `agent_profile` with `readonly = 1` (no writes, no `SET`), `max_execution_time = 5`, `max_result_rows = 10000`, `max_memory_usage` ~500 MB, `SELECT` on `antifraud.*` only, and quota `agent_quota` (per minute: 300 queries, 50 errors, 300k result rows, 100M read rows, 60 s of execution; per hour: 5000 queries, the rest ten times the minute). Limits per investigation live in the agent (`AGENT_MAX_TOOL_CALLS`). It is defined in `deploy/clickhouse/users.d/agent.xml`, not in a migration, because users are server-wide while migrations run per database. Its password comes from the container env via `from_env`; after changing it run `make down && make up`. Other edits of the XML are reloaded by ClickHouse within seconds. Compose mounts that one file, not the whole `users.d/`, since the image writes `default-user.xml` there at startup.
- **Agent queries** live in `agent/queries/*.sql`, one query per file, each an agent tool (`agent/src/agent/tools/catalog.py`): ClickHouse parameters `{name:Type}` only, a `client_id` filter, a fixed `LIMIT`, no database prefix. Rules and timings: `agent/queries/README.md`; tests: `agent/tests/test_agent_queries.py`.
- **Benchmarks:** `docs/benchmarks.md`.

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
- Kafka: from the host use `localhost:9092`; from containers `kafka:29092`.
- The Postgres init scripts (`deploy/compose/postgres/init/`) run only on an empty volume. After changing DB credentials or init SQL: `make clean && make up && make migrate`.

## How to verify changes

```bash
make lint test smoke       # smoke needs make up first
```

All three must pass before you call a change done.
