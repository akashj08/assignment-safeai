# Every target runs in a container. The host needs Docker and make, nothing
# else: no Python, no virtualenv, not even curl.

COMPOSE     ?= docker compose
HA_COMPOSE  ?= docker compose -f compose.ha.yaml
HOST_PORT   ?= 8080
APP_VERSION ?= 1.0.0
TEST_IMAGE  ?= safeai-text:test
LOAD_SECONDS ?= 30
CONCURRENCY ?= 8

# Runs a stdlib-only script inside a throwaway container on the stack's own
# network, so the scripts address services by name and need no host tooling.
RUN_SCRIPT = $(COMPOSE) run --rm -T --no-deps -v "$(CURDIR)/scripts:/scripts:ro"
HA_SCRIPT  = $(HA_COMPOSE) run --rm -T --no-deps -v "$(CURDIR)/scripts:/scripts:ro"

export APP_VERSION
export HOST_PORT

.DEFAULT_GOAL := help
.PHONY: help up down restart logs ps health test smoke verify chaos \
        ha-up ha-down rolling-update load clean

help: ## Show this help
	@echo "SafeAI text service"
	@echo
	@grep -E '^[a-z-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[1m%-16s\033[0m %s\n", $$1, $$2}'
	@echo
	@echo "Start here:  make up  ->  make health  ->  make smoke"

up: ## Build and start the service, waiting until it is healthy
	$(COMPOSE) up -d --build --wait
	@echo
	@echo "service is healthy on http://localhost:$(HOST_PORT)"
	@echo "  health:  http://localhost:$(HOST_PORT)/healthz"
	@echo "  docs:    http://localhost:$(HOST_PORT)/docs"
	@echo "  try it:  make smoke"

down: ## Stop and remove the service
	$(COMPOSE) down --remove-orphans

restart: ## Restart the service in place
	$(COMPOSE) restart

logs: ## Follow the service logs
	$(COMPOSE) logs -f

ps: ## Show container and health status
	$(COMPOSE) ps

health: ## Print the health status and the service's own health response
	@$(COMPOSE) ps --format 'container: {{.Name}}  state: {{.State}}  health: {{.Status}}'
	@echo
	@$(COMPOSE) exec -T app python -c \
		"import urllib.request as u;print('GET /healthz ->',u.urlopen('http://127.0.0.1:8000/healthz',timeout=3).read().decode())"

test: ## Run unit and API tests in a container
	docker build --target test -t $(TEST_IMAGE) .
	docker run --rm $(TEST_IMAGE) pytest $(PYTEST_ARGS)

smoke: ## Run black-box checks against the running service
	@$(RUN_SCRIPT) app python /scripts/smoke.py http://app:8000

verify: test up smoke ## Everything a reviewer needs: tests, start, black-box checks
	@echo
	@echo "verified: tests pass, the service starts healthy, and it answers correctly"

chaos: ## SIGKILL the service and prove it comes back by itself
	@./scripts/chaos.sh

ha-up: ## Stretch: start nginx plus two replicas
	@# Both stacks want the same host port, so free it first.
	@$(COMPOSE) down --remove-orphans >/dev/null 2>&1 || true
	$(HA_COMPOSE) up -d --build --wait
	@echo
	@echo "load-balanced stack is up on http://localhost:$(HOST_PORT)"

ha-down: ## Stretch: stop the load-balanced stack
	$(HA_COMPOSE) down --remove-orphans

rolling-update: ## Stretch: replace both replicas one at a time
	@./scripts/rolling_update.sh

load: ## Stretch: drive traffic and report any dropped requests
	@$(HA_SCRIPT) app-a python /scripts/load.py http://proxy:8080 \
		--seconds $(LOAD_SECONDS) --concurrency $(CONCURRENCY)

clean: ## Remove containers and locally built images
	-$(COMPOSE) down --remove-orphans --volumes
	-$(HA_COMPOSE) down --remove-orphans --volumes
	-docker image rm safeai-text:local $(TEST_IMAGE) 2>/dev/null || true
