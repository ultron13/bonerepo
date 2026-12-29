.PHONY: test lint typecheck format dev dev-down test-int e2e contracts coverage migrate revision backup restore-drill chart-test jenkins jenkins-test jenkins-down grafana grafana-test grafana-down storage-test secrets-test workflows-test alerts-test server-test

UV := uv run
# The group that owns the Docker socket, read where it is known rather than
# assumed. The worker joins it so it can create generators without being root,
# and `make dev` stays one command on a machine that has only Docker.
export PLIMSOLL_DOCKER_GID := $(shell stat -c '%g' /var/run/docker.sock 2>/dev/null || echo 0)

COMPOSE := docker compose -f infrastructure/docker/docker-compose.yml
# The web checks run in a container for the same reason the build does: the
# promise is Docker and make, not a matching local Node.
# Runs as the invoking user, so nothing it writes lands root-owned in the
# tree -- the same reason the contracts target does it.
WEB := docker run --rm -u "$$(id -u):$$(id -g)" -e HOME=/tmp -e npm_config_cache=/tmp/.npm \
  -v "$$PWD/apps/web:/srv" -w /srv node:24-alpine npm
# Playwright needs a browser and its libraries, which the plain node image
# does not carry, and it reaches the stack on the host rather than a
# compose network.
# The browser has to resolve the identity provider by the same name the API
# does, and host networking has no Docker DNS: the name maps to loopback,
# where its published port is.
# The image holds the browser of one version of Playwright: the same as in
# apps/web/package-lock.json, which test_versions.py checks.
WEB_E2E := docker run --rm --network host --add-host idp-fixture:127.0.0.1 -u "$$(id -u):$$(id -g)" -e HOME=/tmp -e npm_config_cache=/tmp/.npm \
  -v "$$PWD/apps/web:/srv" -w /srv \
  -e PLIMSOLL_WEB_URL=http://localhost:3000 \
  mcr.microsoft.com/playwright:v1.66.1-noble \
  sh -c 'npm ci --no-audit --no-fund && npx playwright test'

test:
	$(UV) pytest apps/api/tests/unit apps/worker/tests/unit apps/agent/tests/unit \
	  packages/executor-sdk/tests packages/contracts/python/tests packages/cli/tests -v

lint:
	$(UV) ruff check .
	$(UV) ruff format --check .
	$(WEB) run lint

typecheck:
	$(UV) mypy apps packages images
	$(WEB) run typecheck

format:
	$(UV) ruff format .

dev:
	$(COMPOSE) build generator-image
	$(COMPOSE) up --build -d
	$(COMPOSE) exec -T api alembic -c apps/api/alembic.ini upgrade head
	$(COMPOSE) exec -T api python -m plimsoll_api.seed
	@echo "Plimsoll is up. Web http://localhost:3000  API http://localhost:8000  demo target http://localhost:8080"
	@echo "Sign in with admin@demo.plimsoll.dev / plimsoll-demo-password"

migrate:
	$(COMPOSE) exec -T api alembic -c apps/api/alembic.ini upgrade head

# Written on the host, where it can be edited, against the running database.
revision:
	@test -n "$(m)" || { echo 'usage: make revision m="what changed"' >&2; exit 2; }
	PLIMSOLL_ENVIRONMENT=development \
	PLIMSOLL_DATABASE_URL=postgresql+asyncpg://plimsoll_app:plimsoll_app_dev@localhost:5432/plimsoll \
	PLIMSOLL_MIGRATION_DATABASE_URL=postgresql+asyncpg://plimsoll_owner:plimsoll_owner_dev@localhost:5432/plimsoll \
	PLIMSOLL_REDIS_URL=redis://localhost:6379/0 PLIMSOLL_S3_ENDPOINT=http://localhost:9000 \
	PLIMSOLL_JWT_SECRET=unused PLIMSOLL_CREDENTIAL_KEY=unused \
	$(UV) alembic -c apps/api/alembic.ini revision -m "$(m)"

dev-down:
	$(COMPOSE) down -v

test-int:
	$(UV) pytest apps/api/tests/integration apps/worker/tests/integration -v -m integration

# The seam the API tests cannot reach: what a person sees. Requires `make dev`
# and a browser, so it runs in a container like everything else.
e2e:
	$(WEB_E2E)

# What the whole suite exercises, not just what runs on this machine.
#
# The API and the worker are restarted under coverage, the tests run against
# them, and the processes are stopped so their data is written -- coverage
# flushes at exit, so a container still running has recorded nothing. The
# result is combined with the unit-test run and reported once.
COVERAGE_COMPOSE := $(COMPOSE) -f infrastructure/docker/coverage.yml

coverage:
	rm -rf .coverage-data && mkdir -p .coverage-data
	chmod 777 .coverage-data
	$(COVERAGE_COMPOSE) up -d --build api worker
	@until curl -fsS http://localhost:8000/readyz >/dev/null 2>&1; do sleep 2; done
	uv run --with pytest-cov pytest apps/api/tests/unit apps/worker/tests/unit \
	  apps/agent/tests packages -q --cov --cov-report= || true
	uv run pytest apps/api/tests/integration -q || true
	@# Coverage writes at exit, so the containers have to stop before it exists.
	$(COVERAGE_COMPOSE) stop api worker
	@sleep 3
	cp .coverage-data/.coverage.* . 2>/dev/null || true
	uv run coverage combine
	uv run coverage report
	uv run coverage html -d .coverage-html
	@echo "Detail: .coverage-html/index.html"
	$(COMPOSE) up -d api worker

backup:
	./scripts/backup.sh $(DEST)

# An untested backup is not a backup. This restores the most recent one into a
# scratch database and compares it against the live one, so the procedure is
# exercised on a schedule rather than first attempted during an incident.
restore-drill:
	./scripts/restore-drill.sh

# Generation runs in a container, so the Docker-and-make-only promise holds.
# Both containers run as the invoking user, so the output is not root-owned.
contracts:
	$(COMPOSE) exec -T api python -c \
	  "import json, plimsoll_api.main as m; print(json.dumps(m.app.openapi()))" \
	  > /tmp/plimsoll-openapi.json
	docker run --rm -u "$$(id -u):$$(id -g)" -e HOME=/tmp -e npm_config_cache=/tmp/.npm \
	  -v "$$PWD:/w" -v /tmp:/host-tmp -w /w node:24-alpine sh -c \
	  "mkdir -p packages/contracts/typescript/src && \
	   npx --yes openapi-typescript@7 /host-tmp/plimsoll-openapi.json \
	   -o packages/contracts/typescript/src/generated.ts"

# The install on one server, as somebody new does it, with a load test and a backup.
server-test:
	./infrastructure/single-server/test.sh

# The Helm chart, in a cluster made for it and deleted after. Beyond Docker it
# needs kind, helm and kubectl.
chart-test:
	./infrastructure/kubernetes/test/run.sh

# The example pipelines, on a Jenkins beside `make dev`, at http://localhost:8090.
jenkins:
	./infrastructure/jenkins/run.sh up

# The same, and then every promise they make: a pass, a fail, a push, a cancel.
jenkins-test:
	./infrastructure/jenkins/run.sh test

jenkins-down:
	./infrastructure/jenkins/run.sh down

GRAFANA_COMPOSE := $(COMPOSE) -f infrastructure/grafana/docker-compose.yml

# InfluxDB and Grafana beside `make dev`, with results already going to them.
grafana:
	$(GRAFANA_COMPOSE) up -d --wait influxdb1 influxdb2 grafana
	$(UV) python infrastructure/grafana/trial.py prepare
	@echo "Run a test, and watch it at http://localhost:3001/d/plimsoll-runs"

grafana-test: grafana
	$(UV) python infrastructure/grafana/trial.py prove

grafana-down:
	$(GRAFANA_COMPOSE) rm -sfv influxdb1 influxdb2 grafana

# Load tests with their files in Azure, then in Google Cloud: an emulator of each.
# One of them: make storage-test STORE=azure
storage-test:
	./infrastructure/storage/test.sh $(STORE)

# Secrets in any commit, and mistakes in the workflows. Neither needs the stack.
secrets-test:
	scripts/gitleaks.sh

workflows-test:
	uvx zizmor@1.33.1 .github

# The alerts, on made-up numbers, by Prometheus' own tool.
alerts-test:
	docker run --rm -v "$(CURDIR)/infrastructure:/infrastructure:ro" --entrypoint promtool \
		prom/prometheus:v3.17.0 test rules /infrastructure/prometheus/alerts.test.yaml
