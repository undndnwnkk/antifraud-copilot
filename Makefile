SHELL         := /bin/bash
.DEFAULT_GOAL := help

GO       ?= go
BIN_DIR  := bin
CMD_DIR  := cmd
SERVICES := $(notdir $(wildcard $(CMD_DIR)/*))

LDFLAGS    ?= -s -w
GOTESTARGS ?= -count=1

# Tooling is installed into the repo, versioned by file name, so bumping the
# version below triggers a reinstall on the next `make lint`.
TOOLS_DIR             := $(CURDIR)/.tools
GOLANGCI_LINT_VERSION ?= v2.16.0
GOLANGCI_LINT         := $(TOOLS_DIR)/golangci-lint-$(GOLANGCI_LINT_VERSION)

COMPOSE_FILE ?= deploy/docker-compose.yml

# Fails with a helpful message if $(1) is not a directory under cmd/.
define require_service
	@test -d "$(CMD_DIR)/$(1)" || { \
		echo "error: unknown service '$(1)'; available: $(SERVICES)" >&2; \
		exit 1; \
	}
endef

.PHONY: help build test lint lint-fix fmt tidy up down clean

help: ## Show this help
	@echo "Usage: make <target>"
	@echo
	@grep -hE '^[a-zA-Z_%-]+:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'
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

## ---------- Local stack (stubs) ----------

up: ## Start local stack via docker compose (not implemented yet)
	@echo "TODO: docker compose -f $(COMPOSE_FILE) up -d --build"

down: ## Stop local stack (not implemented yet)
	@echo "TODO: docker compose -f $(COMPOSE_FILE) down"

## ---------- Housekeeping ----------

clean: ## Remove build artifacts
	rm -rf $(BIN_DIR)
