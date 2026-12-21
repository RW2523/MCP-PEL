.DEFAULT_GOAL := help
.PHONY: console-install console-build console-run test-browser openshell-verify openshell-start openshell-stop help bootstrap lint format typecheck test test-contracts test-security test-acceptance run-dev \
        stack-secrets stack-up stack-stop stack-status test-services check-all bench-check spark-smoke \
        secrets-scan check spark-preflight fixtures-summary

UV ?= uv

help:  ## List targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/' | expand -t 20

bootstrap:  ## Create the dev environment from the lockfile
	$(UV) sync --locked

lint:  ## Lint and check formatting
	$(UV) run ruff check .
	$(UV) run ruff format --check .

format:  ## Apply formatting and safe lint fixes
	$(UV) run ruff format .
	$(UV) run ruff check --fix .

typecheck:  ## Strict static typing
	$(UV) run mypy

test:  ## All tests that need no services or hardware
	$(UV) run pytest

test-contracts:  ## Contract tests for shared schemas (adapter suite arrives in P3)
	$(UV) run pytest tests/contract

test-security:  ## Security and repository-hygiene tests, then the secret scan
	$(UV) run pytest tests/security
	$(MAKE) --no-print-directory secrets-scan

secrets-scan:  ## Fail if a tracked or new file contains something that looks like a secret
	git ls-files -z --cached --others --exclude-standard \
	  | xargs -0 $(UV) run detect-secrets-hook --baseline .secrets.baseline

check: lint typecheck test secrets-scan  ## Everything CI runs

test-services:  ## P2 tests against the local PostgreSQL and Keycloak (needs make stack-up)
	$(UV) run pytest -m services tests/services

check-all: check test-services  ## Everything, including the service-backed tests

spark-smoke:  ## Device tests on this DGX Spark (needs make stack-up; starts MCP-PEL's Ollama, then stops it)
	$(UV) run pytest -m spark tests/spark tests/services -v -s

bench-check:  ## PEL-Bench harness self-check with scripted mocks (no model)
	$(UV) run python -m pel_core.bench --backend mock-oracle --repeats 1
	$(UV) run python -m pel_core.bench --backend mock-adversary --repeats 1

test-acceptance:  ## P1 acceptance tests A1-A11: service level, real HTTP, separate process
	$(UV) run pytest tests/unit/test_gateway_service.py tests/integration

run-dev:  ## Start the test-mode gateway on loopback with synthetic data (Ctrl-C to stop)
	PEL_MODE=test PEL_ENABLE_TEST_IDENTITY=true PEL_ENABLE_MOCK_ADAPTERS=true \
	  $(UV) run python -m pel_core.gateway

STACK_ENV = $(wildcard $(HOME)/.config/mcp-pel/stack.env)
COMPOSE = STACK_UID=$$(id -u) STACK_GID=$$(id -g) docker compose $(if $(STACK_ENV),--env-file $(STACK_ENV)) -f deploy/compose.yaml

stack-secrets:  ## Create service passwords outside the repository (never overwrites, prints none)
	$(UV) run python tools/stack_secrets.py

stack-up: stack-secrets  ## Start PostgreSQL and Keycloak on 127.0.0.1 and wait until healthy
	$(COMPOSE) up -d --wait --wait-timeout 300

stack-stop:  ## Stop the MCP-PEL services; containers and data are kept
	$(COMPOSE) stop

stack-status:  ## Show the MCP-PEL services and the addresses they listen on
	$(COMPOSE) ps --format 'table {{.Name}}\t{{.Status}}\t{{.Ports}}'

console-install:  ## Install the console's pinned npm packages (no install scripts run)
	cd console && npm ci --ignore-scripts

console-build:  ## Type-check and build the console and viewer pages into console/dist
	cd console && npm run build

console-run:  ## Run the operator console on 127.0.0.1:8766 (needs make stack-up)
	$(UV) run python -m pel_core.console

test-browser:  ## Browser tests per role for the console and viewer (needs make stack-up, console-build)
	cd console && npx playwright test

openshell-verify:  ## Check MCP-PEL's OpenShell install (binaries, images, keys, config, gateway)
	$(UV) run python tools/openshell_setup.py verify

openshell-start:  ## Start MCP-PEL's OpenShell gateway (user service, loopback, mTLS)
	systemctl --user start mcp-pel-openshell-gateway.service

openshell-stop:  ## Stop MCP-PEL's OpenShell gateway
	systemctl --user stop mcp-pel-openshell-gateway.service

spark-preflight:  ## Read-only hardware inventory; changes nothing
	$(UV) run python -m pel_core.preflight

fixtures-summary:  ## Cohort sizes and digest of the synthetic dataset (no records)
	$(UV) run python -m pel_core.synthetic
