SHELL         := /bin/bash
.DEFAULT_GOAL := help

GO       ?= go
BIN_DIR  := bin
CMD_DIR  := cmd
SERVICES := $(notdir $(wildcard $(CMD_DIR)/*))

LDFLAGS    ?= -s -w
GOTESTARGS ?= -count=1

TOOLS_DIR             := $(CURDIR)/.tools
GOLANGCI_LINT_VERSION ?= v2.16.0
GOLANGCI_LINT         := $(TOOLS_DIR)/golangci-lint-$(GOLANGCI_LINT_VERSION)
GOOSE_VERSION         ?= v3.30.2
GOOSE                 := $(TOOLS_DIR)/goose-$(GOOSE_VERSION)

KIND_VERSION          ?= v0.33.0
KIND                  := $(TOOLS_DIR)/kind-$(KIND_VERSION)
KUBECTL_VERSION       ?= v1.37.4
KUBECTL               := $(TOOLS_DIR)/kubectl-$(KUBECTL_VERSION)
HELM_VERSION          ?= v4.3.3
HELM                  := $(TOOLS_DIR)/helm-$(HELM_VERSION)
TERRAFORM_VERSION     ?= 1.17.3
TERRAFORM             := $(TOOLS_DIR)/terraform-$(TERRAFORM_VERSION)
KUBECTL_SHA256        ?= dbb78632a3ce9f64c5dbe98bf4200d3063ef67f806745cdf95caf0e1497f4ca8
HELM_SHA256           ?= 6cdf79e68da335e67f615c89c9ff090ff4733dbfef5ee8fd5f93ffbdd7460656
TERRAFORM_SHA256      ?= c020da3e2b9e6ab1484119034bfe4233aa2b1669fc10e2455edded020ccd0510
TOOLS_OS              := linux
TOOLS_ARCH            := amd64

MIGRATIONS_DIR ?= migrations/clickhouse
GOOSE_TABLE    ?= default.goose_db_version
KNOWLEDGE_MIGRATIONS_DIR ?= migrations/knowledge
CASES_MIGRATIONS_DIR ?= migrations/cases

PY_DIRS  ?= generator agent
OLLAMA   ?= 1
GEN_ARGS ?=

COMPOSE_FILE ?= deploy/compose/docker-compose.yml
ENV_FILE     ?= .env
COMPOSE      := docker compose --env-file $(ENV_FILE) -f $(COMPOSE_FILE)
OBS_COMPOSE  := docker compose --env-file $(ENV_FILE) -f deploy/compose/observability.yml

define require_service
	@test -d "$(CMD_DIR)/$(1)" || { \
		echo "error: unknown service '$(1)'; available: $(SERVICES)" >&2; \
		exit 1; \
	}
endef

.PHONY: help build test lint lint-fix fmt tidy up down ps logs smoke clean clean-bin \
	py-lint py-test py-test-integration py-test-llm py-fmt gen migrate migrate-clickhouse migrate-status \
	migrate-create migrate-down migrate-knowledge migrate-knowledge-status migrate-knowledge-down \
	knowledge-db index-knowledge obs-up obs-down obs-ps eval-replay topics \
	cases-db migrate-cases migrate-cases-status migrate-cases-down test-integration worker \
	ui-install ui-dev ui-lint ui-test ui-build k8s-tools images \
	kind-up kind-load k8s-secrets helm-deploy kind-deploy kind-down helm-lint deploy-test tf-check app-up app-down

help: ## Show this help
	@echo "Usage: make <target>"
	@echo
	@grep -hE '^[a-zA-Z_%-]+:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}'
	@echo
	@echo "Services: $(SERVICES)"

build: $(addprefix build-,$(SERVICES)) ## Build all services into bin/

build-%: ## Build a single service, e.g. make build-gateway
	$(call require_service,$*)
	@mkdir -p $(BIN_DIR)
	@echo "==> building $*"
	CGO_ENABLED=0 $(GO) build -trimpath -ldflags="$(LDFLAGS)" -o $(BIN_DIR)/$* ./$(CMD_DIR)/$*

run-%: ## Run a service locally, e.g. make run-scoring
	$(call require_service,$*)
	$(GO) run ./$(CMD_DIR)/$*

test: ## Run unit tests (extra flags via GOTESTARGS="-race -v")
	$(GO) test $(GOTESTARGS) ./...

test-integration: ## Run Go integration tests against running infra, needs make up and make migrate
	$(GO) test -tags integration $(GOTESTARGS) ./...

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

$(KIND):
	@echo "==> installing kind $(KIND_VERSION)"
	@mkdir -p $(TOOLS_DIR)
	GOBIN=$(TOOLS_DIR) $(GO) install sigs.k8s.io/kind@$(KIND_VERSION)
	@mv $(TOOLS_DIR)/kind $@

$(KUBECTL):
	@echo "==> installing kubectl $(KUBECTL_VERSION)"
	@mkdir -p $(TOOLS_DIR)
	curl -fsSLo $@.tmp https://dl.k8s.io/release/$(KUBECTL_VERSION)/bin/$(TOOLS_OS)/$(TOOLS_ARCH)/kubectl
	echo "$(KUBECTL_SHA256)  $@.tmp" | sha256sum -c -
	chmod +x $@.tmp && mv $@.tmp $@

$(HELM):
	@echo "==> installing helm $(HELM_VERSION)"
	@mkdir -p $(TOOLS_DIR)
	curl -fsSLo $@.tgz https://get.helm.sh/helm-$(HELM_VERSION)-$(TOOLS_OS)-$(TOOLS_ARCH).tar.gz
	echo "$(HELM_SHA256)  $@.tgz" | sha256sum -c -
	tar -xzf $@.tgz -O $(TOOLS_OS)-$(TOOLS_ARCH)/helm > $@.tmp && rm $@.tgz
	chmod +x $@.tmp && mv $@.tmp $@

$(TERRAFORM):
	@echo "==> installing terraform $(TERRAFORM_VERSION)"
	@mkdir -p $(TOOLS_DIR)
	curl -fsSLo $@.zip https://releases.hashicorp.com/terraform/$(TERRAFORM_VERSION)/terraform_$(TERRAFORM_VERSION)_$(TOOLS_OS)_$(TOOLS_ARCH).zip
	echo "$(TERRAFORM_SHA256)  $@.zip" | sha256sum -c -
	unzip -p $@.zip terraform > $@.tmp && rm $@.zip
	chmod +x $@.tmp && mv $@.tmp $@

k8s-tools: $(KIND) $(KUBECTL) $(HELM) $(TERRAFORM) ## Install pinned kind, kubectl, helm and terraform into .tools/

$(GOOSE):
	@echo "==> installing goose $(GOOSE_VERSION)"
	@mkdir -p $(TOOLS_DIR)
	GOBIN=$(TOOLS_DIR) $(GO) install github.com/pressly/goose/v3/cmd/goose@$(GOOSE_VERSION)
	@mv $(TOOLS_DIR)/goose $@

GOOSE_CH = set -a && . "$(abspath $(ENV_FILE))" && \
	CLICKHOUSE_DB="$${CLICKHOUSE_DB:-antifraud}" && \
	CLICKHOUSE_TRUTH_DB="$${CLICKHOUSE_TRUTH_DB:-antifraud_truth}" && \
	GOOSE_DRIVER=clickhouse && \
	GOOSE_DBSTRING="clickhouse://$${CLICKHOUSE_USER:-default}:$${CLICKHOUSE_PASSWORD}@$${CLICKHOUSE_HOST:-localhost}:$${CLICKHOUSE_NATIVE_PORT:-9000}/default" && \
	GOOSE_TABLE="$(GOOSE_TABLE)" && set +a && \
	$(GOOSE) -env=none -dir $(MIGRATIONS_DIR)

migrate: migrate-clickhouse migrate-knowledge migrate-cases ## Apply all pending migrations (ClickHouse, knowledge, cases), needs make up

migrate-clickhouse: $(ENV_FILE) $(GOOSE) ## Apply pending ClickHouse migrations, needs make up
	$(GOOSE_CH) up

migrate-status: $(ENV_FILE) $(GOOSE) ## Show which migrations are applied, needs make up
	$(GOOSE_CH) status

migrate-create: $(GOOSE) ## Create an SQL migration, e.g. make migrate-create NAME=add_merchants
	@test -n "$(NAME)" || { echo "error: set NAME, e.g. make migrate-create NAME=add_merchants" >&2; exit 1; }
	$(GOOSE) -env=none -dir $(MIGRATIONS_DIR) -s create $(NAME) sql

migrate-down: $(ENV_FILE) $(GOOSE) ## Roll back the last applied migration, needs make up
	$(GOOSE_CH) down

GOOSE_PG = set -a && . "$(abspath $(ENV_FILE))" && \
	KNOWLEDGE_RO_USER="$${KNOWLEDGE_RO_USER:-knowledge_ro}" && \
	KNOWLEDGE_MEMORY_USER="$${KNOWLEDGE_MEMORY_USER:-knowledge_memory}" && \
	GOOSE_DRIVER=postgres && \
	GOOSE_DBSTRING="postgres://$${KNOWLEDGE_DB_USER:-knowledge}:$${KNOWLEDGE_DB_PASSWORD}@localhost:$${POSTGRES_PORT:-5432}/$${KNOWLEDGE_DB_NAME:-knowledge}?sslmode=disable" && \
	set +a && \
	$(GOOSE) -env=none -dir $(KNOWLEDGE_MIGRATIONS_DIR)

knowledge-db: $(ENV_FILE) ## Create the knowledge database and roles in a running Postgres (safe to rerun)
	$(COMPOSE) exec -T postgres bash /docker-entrypoint-initdb.d/02-create-knowledge-db.sh

migrate-knowledge: $(ENV_FILE) $(GOOSE) ## Apply pending knowledge (pgvector) migrations, needs make up
	$(GOOSE_PG) up

migrate-knowledge-status: $(ENV_FILE) $(GOOSE) ## Show applied knowledge migrations
	$(GOOSE_PG) status

migrate-knowledge-down: $(ENV_FILE) $(GOOSE) ## Roll back the last knowledge migration
	$(GOOSE_PG) down

GOOSE_CASES = set -a && . "$(abspath $(ENV_FILE))" && \
	CASE_API_DB_USER="$${CASE_API_DB_USER:-case_api}" && \
	GOOSE_DRIVER=postgres && \
	GOOSE_DBSTRING="postgres://$${POSTGRES_USER:-antifraud}:$${POSTGRES_PASSWORD}@localhost:$${POSTGRES_PORT:-5432}/$${POSTGRES_DB:-cases}?sslmode=disable" && \
	set +a && \
	$(GOOSE) -env=none -dir $(CASES_MIGRATIONS_DIR)

cases-db: $(ENV_FILE) ## Create the case-api database role in a running Postgres (safe to rerun)
	$(COMPOSE) exec -T postgres bash /docker-entrypoint-initdb.d/03-create-case-api-role.sh

migrate-cases: $(ENV_FILE) $(GOOSE) ## Apply pending case-api (Postgres cases) migrations, needs make up
	$(GOOSE_CASES) up

migrate-cases-status: $(ENV_FILE) $(GOOSE) ## Show applied case-api migrations
	$(GOOSE_CASES) status

migrate-cases-down: $(ENV_FILE) $(GOOSE) ## Roll back the last case-api migration
	$(GOOSE_CASES) down

index-knowledge: $(ENV_FILE) ## Embed agent/knowledge/*.md into pgvector, needs make up, migrate and ollama with bge-m3
	uv run --directory agent agent index-knowledge

py-lint: ## Lint Python projects (generator, agent): ruff check, ruff format --check, mypy
	@set -e; for dir in $(PY_DIRS); do \
		echo "==> $$dir"; \
		uv run --directory $$dir ruff check; \
		uv run --directory $$dir ruff format --check; \
		uv run --directory $$dir mypy; \
	done

py-test: ## Run Python tests of every project
	@set -e; for dir in $(PY_DIRS); do \
		echo "==> $$dir"; \
		uv run --directory $$dir pytest; \
	done

py-test-integration: $(GOOSE) ## Run Python integration tests, needs make up migrate gen and Ollama with bge-m3; OLLAMA=0 skips the tests that embed
	@set -e; for dir in $(PY_DIRS); do \
		echo "==> $$dir"; \
		marks="integration"; \
		if [ "$$dir" = agent ] && [ "$(OLLAMA)" = 0 ]; then marks="integration and not ollama"; fi; \
		GOOSE=$(GOOSE) MIGRATIONS_DIR=$(abspath $(MIGRATIONS_DIR)) \
			uv run --directory $$dir pytest -m "$$marks"; \
	done

py-test-llm: $(ENV_FILE) ## Run the agent end to end against the real LLM (costs money), needs make up migrate gen
	uv run --directory agent pytest -m llm

gen: $(ENV_FILE) ## Generate payments into ClickHouse, needs make up; through Kafka: GEN_ARGS="--sink kafka"
	uv run --directory generator generator $(GEN_ARGS)

py-fmt: ## Format Python and apply ruff auto-fixes in every project
	@set -e; for dir in $(PY_DIRS); do \
		echo "==> $$dir"; \
		uv run --directory $$dir ruff check --fix; \
		uv run --directory $$dir ruff format; \
	done

$(ENV_FILE):
	@echo "error: $(ENV_FILE) not found; create it: cp .env.example $(ENV_FILE)" >&2
	@exit 1

up: $(ENV_FILE) ## Start infra (kafka, clickhouse, redis, postgres, keycloak), wait until healthy, create topics
	$(COMPOSE) up -d --wait
	@$(MAKE) --no-print-directory topics

KAFKA_TOPICS ?= payments:6 payments.dlq:1 alerts:3 alerts.dlq:1 case-events:3

topics: $(ENV_FILE) ## Create the Kafka topics the services use (safe to rerun), needs make up
	@set -e; for spec in $(KAFKA_TOPICS); do \
		name="$${spec%:*}"; partitions="$${spec#*:}"; \
		$(COMPOSE) exec -T kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:29092 \
			--create --if-not-exists --topic "$$name" --partitions "$$partitions" --replication-factor 1 \
			>/dev/null; \
		echo "topic $$name: $$partitions partitions"; \
	done

obs-up: $(ENV_FILE) ## Start Prometheus, Pushgateway, Grafana (:3001) and Langfuse (:3000), memory limits add up to 4 GB
	$(OBS_COMPOSE) up -d --wait

APP_COMPOSE := docker compose --env-file $(ENV_FILE) -f deploy/compose/app.yml

app-up: $(ENV_FILE) ## Build and start ingest, scoring, case-api, gateway (:8080) and the UI (:5173) in Docker, needs make up migrate
	$(APP_COMPOSE) up -d --build --wait

app-down: $(ENV_FILE) ## Stop the services started by make app-up
	$(APP_COMPOSE) down

obs-down: $(ENV_FILE) ## Stop the observability stack, keep its volumes
	$(OBS_COMPOSE) down

obs-ps: $(ENV_FILE) ## Show observability containers
	$(OBS_COMPOSE) ps

worker: $(ENV_FILE) ## Run the agent worker: investigations requested in case-api (costs LLM tokens), needs case-api
	uv run --directory agent agent worker

IMAGE_PREFIX ?= antifraud
IMAGE_TAG    ?= dev
IMAGES       := $(addprefix $(IMAGE_PREFIX)/,$(SERVICES) agent ui)

images: $(addprefix image-,$(SERVICES)) image-agent image-ui ## Build every service image ($(IMAGE_PREFIX)/<name>:$(IMAGE_TAG))

image-agent: ## Build the agent worker image
	docker build -t $(IMAGE_PREFIX)/agent:$(IMAGE_TAG) agent

image-ui: ## Build the analyst UI image (nginx)
	docker build -t $(IMAGE_PREFIX)/ui:$(IMAGE_TAG) ui

image-%: ## Build one Go service image, e.g. make image-gateway
	$(call require_service,$*)
	docker build -f deploy/docker/go.Dockerfile --build-arg SERVICE=$* -t $(IMAGE_PREFIX)/$*:$(IMAGE_TAG) .

KIND_CLUSTER   ?= antifraud
K8S_NAMESPACE  ?= antifraud
HELM_RELEASE   ?= antifraud
HELM_CHART     := deploy/helm/antifraud
TF_DIR         := deploy/terraform
KUBECTX        := --context kind-$(KIND_CLUSTER)
K8S_SECRET_KEYS := CH_INGEST_PASSWORD REDIS_PASSWORD CASE_API_DB_PASSWORD CH_AGENT_PASSWORD ANTHROPIC_API_KEY \
	AGENT_CLIENT_SECRET KNOWLEDGE_RO_PASSWORD KNOWLEDGE_MEMORY_PASSWORD

kind-up: $(TERRAFORM) ## Create the kind cluster and namespace with Terraform, joined to the compose network; needs make up
	$(TERRAFORM) -chdir=$(TF_DIR) init -input=false
	$(TERRAFORM) -chdir=$(TF_DIR) apply -input=false -auto-approve -var cluster_name=$(KIND_CLUSTER) -var namespace=$(K8S_NAMESPACE)

kind-load: $(KIND) ## Load the service images into the kind cluster
	@set -e; for image in $(IMAGES); do $(KIND) load docker-image --name $(KIND_CLUSTER) $$image:$(IMAGE_TAG); done

k8s-secrets: $(ENV_FILE) $(KUBECTL) ## Create the services' Secret in the cluster from .env (only the keys they use)
	@set -a && . "$(abspath $(ENV_FILE))" && set +a && \
	$(KUBECTL) $(KUBECTX) -n $(K8S_NAMESPACE) create secret generic antifraud-secrets --dry-run=client -o yaml \
		--from-env-file=<(for key in $(K8S_SECRET_KEYS); do printf '%s=%s\n' "$$key" "$${!key}"; done) | \
	$(KUBECTL) $(KUBECTX) -n $(K8S_NAMESPACE) apply -f - >/dev/null && echo "secret antifraud-secrets: $(words $(K8S_SECRET_KEYS)) keys"

helm-deploy: $(HELM) ## Install or upgrade the chart in the kind cluster; extra flags: HELM_ARGS="--set services.agent.replicas=1"
	$(HELM) upgrade --install $(HELM_RELEASE) $(HELM_CHART) --kube-context kind-$(KIND_CLUSTER) -n $(K8S_NAMESPACE) \
		--set image.tag=$(IMAGE_TAG) --set-string rollout="$$(date +%s)" --wait --timeout 8m $(HELM_ARGS)

KIND_DEPLOY_STEPS := images kind-up kind-load k8s-secrets helm-deploy

kind-deploy: ## Everything: build images, create the cluster, load, secret, deploy
	@set -e; for step in $(KIND_DEPLOY_STEPS); do $(MAKE) --no-print-directory $$step; done

kind-down: $(TERRAFORM) ## Delete the kind cluster
	$(TERRAFORM) -chdir=$(TF_DIR) destroy -input=false -auto-approve -var cluster_name=$(KIND_CLUSTER) -var namespace=$(K8S_NAMESPACE)

deploy-test: $(HELM) ## Test the deploy targets with stub tools, and the worker's shutdown time in the chart
	HELM=$(HELM) scripts/deploy_test.sh

helm-lint: $(HELM) ## Lint and render the Helm chart
	$(HELM) lint $(HELM_CHART)
	$(HELM) template $(HELM_RELEASE) $(HELM_CHART) --set services.agent.replicas=1 >/dev/null

tf-check: $(TERRAFORM) ## Check Terraform formatting and validate the configuration
	$(TERRAFORM) -chdir=$(TF_DIR) fmt -check -recursive
	$(TERRAFORM) -chdir=$(TF_DIR) init -input=false -backend=false >/dev/null
	$(TERRAFORM) -chdir=$(TF_DIR) validate

UI_DIR := ui

ui-install: ## Install the analyst UI's npm dependencies from the lockfile
	npm --prefix $(UI_DIR) ci

ui-dev: ## Run the analyst UI on http://localhost:5173 (needs gateway, case-api and Keycloak)
	npm --prefix $(UI_DIR) run dev

ui-lint: ## Lint and type-check the analyst UI
	npm --prefix $(UI_DIR) run lint

ui-test: ## Run the analyst UI's tests
	npm --prefix $(UI_DIR) test

ui-build: ## Build the analyst UI into ui/dist
	npm --prefix $(UI_DIR) run build

eval-replay: ## Replay the recorded agent eval run without any service or API key
	uv run --directory agent agent eval-replay evals/runs/claude-opus-5-5.json

down: $(ENV_FILE) ## Stop infra (and make app-up services), keep data volumes
	$(APP_COMPOSE) down
	$(COMPOSE) down

ps: $(ENV_FILE) ## Show infra containers and their health
	$(COMPOSE) ps

logs: $(ENV_FILE) ## Follow infra logs, e.g. make logs or make logs S=kafka
	$(COMPOSE) logs -f --tail=100 $(S)

smoke: $(ENV_FILE) ## Smoke-test running infra and gateway (run after make up)
	ENV_FILE=$(ENV_FILE) COMPOSE_FILE=$(COMPOSE_FILE) GO=$(GO) ./scripts/smoke.sh

clean: $(ENV_FILE) ## Stop infra (and make app-up services) and DELETE its data volumes
	$(APP_COMPOSE) down
	$(COMPOSE) down -v

clean-bin: ## Remove build artifacts
	rm -rf $(BIN_DIR)
