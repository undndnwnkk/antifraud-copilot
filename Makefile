SHELL         := /bin/bash
.DEFAULT_GOAL := help

GO       ?= go
BIN_DIR  := bin
CMD_DIR  := cmd
SERVICES := $(notdir $(wildcard $(CMD_DIR)/*))

LDFLAGS    ?= -s -w
GOTESTARGS ?= -count=1

# Tooling is installed into the repo, versioned by file name, so bumping the
# version below triggers a reinstall on the next target that uses the tool.
TOOLS_DIR             := $(CURDIR)/.tools
GOLANGCI_LINT_VERSION ?= v2.16.0
GOLANGCI_LINT         := $(TOOLS_DIR)/golangci-lint-$(GOLANGCI_LINT_VERSION)
GOOSE_VERSION         ?= v3.30.2
GOOSE                 := $(TOOLS_DIR)/goose-$(GOOSE_VERSION)

# For now every migration target works on ClickHouse.
MIGRATIONS_DIR ?= migrations/clickhouse
GOOSE_TABLE    ?= default.goose_db_version

PY_DIR ?= generator
UV     := uv run --directory $(PY_DIR)
GEN_ARGS ?=

COMPOSE_FILE ?= deploy/compose/docker-compose.yml
ENV_FILE     ?= .env
COMPOSE      := docker compose --env-file $(ENV_FILE) -f $(COMPOSE_FILE)

# Fails with a helpful message if $(1) is not a directory under cmd/.
define require_service
	@test -d "$(CMD_DIR)/$(1)" || { \
		echo "error: unknown service '$(1)'; available: $(SERVICES)" >&2; \
		exit 1; \
	}
endef

.PHONY: help build test lint lint-fix fmt tidy up down ps logs smoke clean clean-bin \
	py-lint py-test py-test-integration py-fmt gen migrate migrate-status migrate-create migrate-down

help: ## Show this help
	@echo "Usage: make <target>"
	@echo
	@grep -hE '^[a-zA-Z_%-]+:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}'
	@echo
	@echo "Services: $(SERVICES)"

## ---------- Build & run ----------

build: $(addprefix build-,$(SERVICES)) ## Build all services into bin/

build-%: ## Build a single service, e.g. make build-gateway
	$(call require_service,$*)
	@mkdir -p $(BIN_DIR)
	@echo "==> building $*"
	CGO_ENABLED=0 $(GO) build -trimpath -ldflags="$(LDFLAGS)" -o $(BIN_DIR)/$* ./$(CMD_DIR)/$*

run-%: ## Run a service locally, e.g. make run-scoring
	$(call require_service,$*)
	$(GO) run ./$(CMD_DIR)/$*

## ---------- Quality ----------

test: ## Run unit tests (extra flags via GOTESTARGS="-race -v")
	$(GO) test $(GOTESTARGS) ./...

lint: $(GOLANGCI_LINT) ## Run golangci-lint
	$(GOLANGCI_LINT) run ./...

lint-fix: $(GOLANGCI_LINT) ## Run golangci-lint and apply auto-fixes
	$(GOLANGCI_LINT) run --fix ./...

fmt: $(GOLANGCI_LINT) ## Format code (gofmt + goimports via golangci-lint)
	$(GOLANGCI_LINT) fmt ./...

tidy: ## Tidy go.mod / go.sum
	$(GO) mod tidy

$(GOLANGCI_LINT):
	@echo "==> installing golangci-lint $(GOLANGCI_LINT_VERSION)"
	@mkdir -p $(TOOLS_DIR)
	GOBIN=$(TOOLS_DIR) $(GO) install github.com/golangci/golangci-lint/v2/cmd/golangci-lint@$(GOLANGCI_LINT_VERSION)
	@mv $(TOOLS_DIR)/golangci-lint $@

$(GOOSE):
	@echo "==> installing goose $(GOOSE_VERSION)"
	@mkdir -p $(TOOLS_DIR)
	GOBIN=$(TOOLS_DIR) $(GO) install github.com/pressly/goose/v3/cmd/goose@$(GOOSE_VERSION)
	@mv $(TOOLS_DIR)/goose $@

## ---------- Migrations (goose, ClickHouse) ----------

# Loads $(ENV_FILE) and runs goose against ClickHouse over the native protocol.
# -env=none: goose would otherwise read .env itself, looking for GOOSE_* vars.
GOOSE_CH = set -a && . "$(abspath $(ENV_FILE))" && \
	CLICKHOUSE_DB="$${CLICKHOUSE_DB:-antifraud}" && \
	CLICKHOUSE_TRUTH_DB="$${CLICKHOUSE_TRUTH_DB:-antifraud_truth}" && \
	GOOSE_DRIVER=clickhouse && \
	GOOSE_DBSTRING="clickhouse://$${CLICKHOUSE_USER:-default}:$${CLICKHOUSE_PASSWORD}@$${CLICKHOUSE_HOST:-localhost}:$${CLICKHOUSE_NATIVE_PORT:-9000}/default" && \
	GOOSE_TABLE="$(GOOSE_TABLE)" && set +a && \
	$(GOOSE) -env=none -dir $(MIGRATIONS_DIR)

migrate: $(ENV_FILE) $(GOOSE) ## Apply all pending migrations, needs make up
	$(GOOSE_CH) up

migrate-status: $(ENV_FILE) $(GOOSE) ## Show which migrations are applied, needs make up
	$(GOOSE_CH) status

migrate-create: $(GOOSE) ## Create an SQL migration, e.g. make migrate-create NAME=add_merchants
	@test -n "$(NAME)" || { echo "error: set NAME, e.g. make migrate-create NAME=add_merchants" >&2; exit 1; }
	$(GOOSE) -env=none -dir $(MIGRATIONS_DIR) -s create $(NAME) sql

migrate-down: $(ENV_FILE) $(GOOSE) ## Roll back the last applied migration, needs make up
	$(GOOSE_CH) down

## ---------- Python (uv, PY_DIR=generator) ----------

py-lint: ## Lint Python: ruff check, ruff format --check, mypy
	$(UV) ruff check
	$(UV) ruff format --check
	$(UV) mypy

py-test: ## Run Python tests
	$(UV) pytest

py-test-integration: $(GOOSE) ## Run Python integration tests on scratch databases, needs make up
	GOOSE=$(GOOSE) MIGRATIONS_DIR=$(abspath $(MIGRATIONS_DIR)) $(UV) pytest -m integration

gen: $(ENV_FILE) ## Generate payments into ClickHouse, needs make up; flags: GEN_ARGS="--seed 7"
	$(UV) generator $(GEN_ARGS)

py-fmt: ## Format Python and apply ruff auto-fixes
	$(UV) ruff check --fix
	$(UV) ruff format

## ---------- Local infra (docker compose) ----------

$(ENV_FILE):
	@echo "error: $(ENV_FILE) not found; create it: cp .env.example $(ENV_FILE)" >&2
	@exit 1

up: $(ENV_FILE) ## Start infra (kafka, clickhouse, redis, postgres, keycloak) and wait until healthy
	$(COMPOSE) up -d --wait

down: $(ENV_FILE) ## Stop infra, keep data volumes
	$(COMPOSE) down

ps: $(ENV_FILE) ## Show infra containers and their health
	$(COMPOSE) ps

logs: $(ENV_FILE) ## Follow infra logs, e.g. make logs or make logs S=kafka
	$(COMPOSE) logs -f --tail=100 $(S)

smoke: $(ENV_FILE) ## Smoke-test running infra and gateway (run after make up)
	ENV_FILE=$(ENV_FILE) COMPOSE_FILE=$(COMPOSE_FILE) GO=$(GO) ./scripts/smoke.sh

clean: $(ENV_FILE) ## Stop infra and DELETE its data volumes
	$(COMPOSE) down -v

## ---------- Housekeeping ----------

clean-bin: ## Remove build artifacts
	rm -rf $(BIN_DIR)
