# CLAUDE.md

Brief for AI assistants working in this repo. What the project is, architecture, quick start and ports: [README.md](README.md).

## Repo layout

- `cmd/<service>/` — `main.go` per Go service (`gateway`, `ingest`, `scoring`, `case-api`): config, wiring, run. Keep it thin.
- `internal/<service>/` — business logic of each service (`caseapi`, `gateway`, `ingest`, `scoring`).
- `internal/platform/` — shared building blocks: `health` (`/healthz`), `httpserver` (PORT config, graceful shutdown), `logging` (slog JSON).
- `agent/` — Python AI agent (LangGraph + Claude Agent SDK) that investigates cases.
- `agent/queries/` — the agent's read-only SQL catalog, one query per file, future agent tools; rules and benchmark in its README.
- `generator/` — Python generator of synthetic payments.
- `api/` — API contracts.
- `deploy/compose/` — local infra (docker compose) and Postgres init scripts.
- `deploy/clickhouse/users.d/` — ClickHouse users from config: `agent.xml` defines the agent's read-only `agent_ro`.
- `migrations/clickhouse/` — goose SQL migrations for ClickHouse (`make migrate-*`).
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
make py-lint py-test       # Python: ruff check + format check + mypy, pytest
make py-fmt                # Python: ruff --fix + ruff format
make py-test-integration   # Python tests marked integration, needs make up, make migrate and make gen
make gen                   # generate payments into ClickHouse, needs make up; GEN_ARGS="--seed 7 --dry-run"
make migrate               # apply pending ClickHouse migrations, needs make up; make migrate-status / migrate-down
make migrate-create NAME=add_merchants   # new goose SQL migration in migrations/clickhouse/
```

## Conventions

- **Money:** `int64` in kopecks (minor units). Never `float32`/`float64` for amounts, not even in tests or JSON.
- **Errors:** wrap with context: `fmt.Errorf("load case %d: %w", id, err)`. Compare with `errors.Is` / `errors.As`, not `==`.
- **Logging:** `log/slog` only, key-value pairs (`log.Info("case created", "case_id", id)`); no `fmt.Println` or `log.Printf`. Logger comes from `internal/platform/logging`.
- **Context:** `ctx context.Context` is the first argument of anything that does I/O or may block. Pass the caller's ctx down; don't create `context.Background()` inside handlers.
- **Imports:** goimports groups this module last (`github.com/undndnwnkk/antifraud-copilot/...`); `make fmt` does it.
- **Commits:** Conventional Commits `type(scope): summary` (`feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `ci`). One logical change per commit. No `Co-Authored-By` or other AI attribution.

## Python

- **Tooling:** `uv` only, no pip/poetry. One uv project per component (`generator/`, later `agent/`), each with its own `pyproject.toml`, `uv.lock` (committed) and `.python-version`. Make targets use `uv run --directory <dir> ...`; no venv activation needed. Template for a new component: copy `generator/`.
- **Layout:** src-layout (`src/<package>/`); the package is installed into `.venv`, so import it by name (`from generator import ...`), never via `src.` or relative paths to files.
- **Python:** 3.12+ (`requires-python`, ruff `target-version`, mypy `python_version`).
- **Lint & types:** ruff rules `E,F,I,B,UP`; `mypy --strict`. Type hints on every function, tests included.
- **Models:** pydantic for data models (events, configs, DTOs), not dicts or bare dataclasses.
- **Money:** `int` in kopecks, same as Go. Never `float` for amounts, not even in tests or JSON.
- **Dependencies:** add only when used (`uv add <pkg>`, dev: `uv add --dev <pkg>`).

## Never

- Commit `.env`. New settings go to `.env.example` with a safe default, and are read from env in code.
- Touch another owner's DB schema: `cases` belongs to case-api, `keycloak` to Keycloak. Only change tables of the service you work on, via its migrations.
- Give the agent write access to ClickHouse: its tools are read-only SQL.
- Build agent SQL from strings: queries live in `agent/queries/*.sql` with ClickHouse parameters `{name:Type}`, filter by `client_id`, and end in a `LIMIT`.
- Give the agent access to the `antifraud_truth` database: fraud labels live there for evals only; grant it `antifraud` alone.
- Let code approve or reject a case. Only a human analyst decides; the agent and scoring only suggest.

## Gotchas

- Do not set `PORT` in `.env`: every Go service reads it, they would all bind the same port. Defaults: gateway 8080, ingest 8081, scoring 8082, case-api 8083.
- Postgres listens on host port **5433**, not 5432.
- Kafka: from the host use `localhost:9092`; from containers `kafka:29092`.
- The Postgres init scripts (`deploy/compose/postgres/init/`) run only on an empty volume. After changing DB credentials or init SQL: `make clean && make up && make migrate`.
- ClickHouse schema lives only in `migrations/clickhouse/`. Never edit an applied migration: add the next number. ClickHouse has no transactional DDL, so write `CREATE ... IF NOT EXISTS` / `DROP ... IF EXISTS` to make a half-applied migration safe to rerun. Database names come from env via `-- +goose ENVSUB ON` (`${CLICKHOUSE_DB}`, `${CLICKHOUSE_TRUTH_DB}`), so tests apply the same files to scratch databases. goose connects to the `default` database and keeps its version table in `default.goose_db_version`, outside `antifraud`, so the agent's read-only user never sees it; the migrations create both app databases.
- A materialized view sees only rows inserted after it exists: there is no backfill. After a migration adds one (like `client_daily_mv`), run `make gen` to rewrite payments and fill it.
- The agent connects to ClickHouse as `agent_ro` (`CH_AGENT_USER`, `CH_AGENT_PASSWORD`): profile `agent_profile` with `readonly = 1`, 5 s, 10 000 result rows, ~500 MB, and `SELECT` on `antifraud.*` only. It lives in `deploy/clickhouse/users.d/agent.xml`, not in a migration: users are server-wide while migrations run per database, scratch ones included. The password comes from the container env via `from_env`; after changing it or the XML run `make down && make up`, no `make clean` needed. Compose mounts that one file, not the whole `users.d/`: the image writes `default-user.xml` there at startup.

## How to verify changes

```bash
make lint test smoke       # smoke needs make up first
```

All three must pass before you call a change done.
