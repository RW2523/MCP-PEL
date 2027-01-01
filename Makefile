.DEFAULT_GOAL := help
.PHONY: console-install console-build console-run test-browser openshell-verify k3s-verify certify openshell-start openshell-stop help bootstrap lint format typecheck test test-contracts test-security test-acceptance run-dev \
        stack-secrets stack-up stack-stop stack-status test-services check-all bench-check spark-smoke \
        docs release-check measure \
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

test-parallel:  ## The same tests in parallel parts (under a minute on the Spark)
	tools/test_parallel.sh

test-contracts:  ## Contract tests: shared schemas and the adapter contract suite
	$(UV) run pytest tests/contract

test-security:  ## Security and repository-hygiene tests, then the secret scan
	$(UV) run pytest tests/security
	$(MAKE) --no-print-directory secrets-scan

secrets-scan:  ## Fail if a tracked or new file contains something that looks like a secret
	git ls-files -z --cached --others --exclude-standard \
	  | xargs -0 $(UV) run detect-secrets-hook --baseline .secrets.baseline

check: lint typecheck test secrets-scan  ## Everything CI runs

test-services:  ## Tests against the local PostgreSQL, Keycloak and Qdrant (needs make stack-up)
	$(UV) run pytest -m services tests/services

check-all: check test-services  ## Everything, including the service-backed tests

spark-smoke:  ## Device tests on this DGX Spark (needs make stack-up; starts and stops MCP-PEL's own Ollama, vLLM and ComfyUI, uses OpenShell, restarts its own PostgreSQL and Keycloak in drills)
	$(UV) run pytest -m spark tests/spark tests/services -v -s

docs:  ## Generated documents match the code: tool reference, application API, SBOM, licence report, adapter certification
	$(UV) run python tools/tool_reference.py --check
	$(UV) run python tools/api_reference.py --check
	$(UV) run python tools/capability_inventory.py --check
	$(UV) run python tools/sbom.py --check
	$(UV) run python tools/certify_adapter.py

certify:  ## Certify every adapter manifest (D1, ADR-0040); a draft: make certify MANIFEST=<path>
	$(UV) run python tools/certify_adapter.py $(MANIFEST)

release-check: docs  ## Release evidence on this Spark: docs, OpenShell install, encrypted backup and restore drill
	$(UV) run python tools/openshell_setup.py verify
	$(UV) run python tools/backup.py round-trip

measure:  ## Control-plane measurements on this Spark (needs make stack-up; no models)
	$(UV) run python tools/measure.py var/measure.json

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

stack-up: stack-secrets  ## Start PostgreSQL, Keycloak and Qdrant on 127.0.0.1 and wait until healthy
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
	cd console && BROWSER_HOST_RULES="$$(cd .. && $(UV) run python tools/host_rules.py)" npx playwright test

openshell-verify:  ## Check MCP-PEL's OpenShell install (binaries, images, keys, config, gateway)
	$(UV) run python tools/openshell_setup.py verify

k3s-verify:  ## Check MCP-PEL's K3s without sudo (E6): GPU, identities, admission, pod lockdown, Ollama
	$(UV) run pytest -m spark tests/services/test_e6_k3s_device.py -v -s

GATEWAY_UNIT = $(HOME)/.config/systemd/user/mcp-pel-gateway.service

.PHONY: gateway-install
gateway-install:  ## Run the gateway always: install, enable and start it as a user service (needs make stack-up)
	mkdir -p "$(dir $(GATEWAY_UNIT))"
	sed 's|@REPO@|$(CURDIR)|g' deploy/systemd/mcp-pel-gateway.service > "$(GATEWAY_UNIT)"
	systemctl --user daemon-reload
	systemctl --user enable --now mcp-pel-gateway.service

.PHONY: gateway-uninstall
gateway-uninstall:  ## Stop the always-on gateway and remove its user service
	systemctl --user disable --now mcp-pel-gateway.service
	rm -f "$(GATEWAY_UNIT)"
	systemctl --user daemon-reload

openshell-start:  ## Start MCP-PEL's OpenShell gateway (user service, loopback, mTLS)
	systemctl --user start mcp-pel-openshell-gateway.service

openshell-stop:  ## Stop MCP-PEL's OpenShell gateway
	systemctl --user stop mcp-pel-openshell-gateway.service

spark-preflight:  ## Read-only hardware inventory; changes nothing
	$(UV) run python -m pel_core.preflight

fixtures-summary:  ## Cohort sizes and digest of the synthetic dataset (no records)
	$(UV) run python -m pel_core.synthetic
