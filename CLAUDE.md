# CLAUDE.md

Brief for AI assistants working in this repo. What the project is, architecture, quick start and ports: [README.md](README.md).

## Repo layout

- `cmd/<service>/` — `main.go` per Go service (`gateway`, `ingest`, `scoring`, `case-api`): config, wiring, run. Keep it thin.
- `internal/<service>/` — business logic of each service (`caseapi`, `gateway`, `ingest`, `scoring`).
- `internal/platform/` — shared building blocks: `health` (`/healthz`), `httpserver` (PORT config, graceful shutdown), `logging` (slog JSON).
- `agent/` — Python AI agent (LangGraph + Claude Agent SDK) that investigates cases.
- `generator/` — Python generator of synthetic payments.
- `api/` — API contracts.
- `deploy/compose/` — local infra (docker compose) and Postgres init scripts.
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
make py-test-integration   # Python tests marked integration, needs make up
make gen                   # generate payments into ClickHouse, needs make up; GEN_ARGS="--seed 7 --dry-run"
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
- Give the agent access to the `antifraud_truth` database: fraud labels live there for evals only; grant it `antifraud` alone.
- Let code approve or reject a case. Only a human analyst decides; the agent and scoring only suggest.

## Gotchas

- Do not set `PORT` in `.env`: every Go service reads it, they would all bind the same port. Defaults: gateway 8080, ingest 8081, scoring 8082, case-api 8083.
- Postgres listens on host port **5433**, not 5432.
- Kafka: from the host use `localhost:9092`; from containers `kafka:29092`.
- The Postgres and ClickHouse init scripts (`deploy/compose/postgres/init/`, `deploy/clickhouse/init/`) run only on an empty volume. After changing DB credentials or init SQL: `make clean && make up`.

## How to verify changes

```bash
make lint test smoke       # smoke needs make up first
```

All three must pass before you call a change done.
