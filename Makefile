# GNU make 3.81, the default make on macOS, ignores .SHELLFLAGS. A failed command
# inside a recipe can then pass. GNU make 3.82 added the oneshell feature, so a make
# without it is too old. make adds ".  Stop." after the message: no final full stop.
ifeq ($(filter oneshell,$(.FEATURES)),)
$(error GNU make 3.82 or later is needed. On macOS, run `brew install make` and use `gmake`)
endif

SHELL := bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := check
MAKEFLAGS += --warn-undefined-variables --no-builtin-rules

RUN := uv run --locked
# Narrow check-fast to the area you are changing: make check-fast TESTS=apps/billing
TESTS ?=

# On the host, the gate reaches the compose db on its published port (docker compose up -d db).
# compose, CI and App Platform set DATABASE_URL, so this default does not apply there.
POSTGRES_PORT ?= 5432
export DATABASE_URL ?= postgres://postgres:postgres@localhost:$(POSTGRES_PORT)/app

.PHONY: install format lint types test test-cov migrations-check audit check check-fast run migrate

# The gate always runs against the test settings, whatever .env selects for the dev server.
types test test-cov migrations-check check check-fast: export DJANGO_SETTINGS_MODULE := config.settings.test

install:
	uv sync --locked

format:
	$(RUN) ruff format .
	$(RUN) ruff check --fix .

lint:
	$(RUN) ruff check .
	$(RUN) ruff format --check .

types:
	$(RUN) mypy .

test:
	$(RUN) pytest $(TESTS)

test-cov:
	$(RUN) pytest --cov --cov-report=term-missing

migrations-check:
	$(RUN) python manage.py makemigrations --check --dry-run

audit:
	reqs="$$(mktemp)"; trap 'rm -f "$$reqs"' EXIT; \
	uv export --locked --no-dev --format requirements-txt --quiet --output-file "$$reqs"; \
	$(RUN) pip-audit --strict --disable-pip --requirement "$$reqs"

check: lint types test-cov migrations-check audit

check-fast: lint types
	$(RUN) pytest -m "not slow" -x -q $(TESTS)

run:
	$(RUN) python manage.py runserver 0.0.0.0:8000

migrate:
	$(RUN) python manage.py migrate

# Kit and project fragments (make/*.mk) add prerequisites to the targets above, e.g.
# `check: lint-templates`. Last, so a fragment never becomes the default goal.
-include make/*.mk
