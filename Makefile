SHELL := /bin/bash

.PHONY: dev.up dev.down migrate ingest.sample ask eval.quick eval.full format test build

dev.up:
\tdocker compose up -d --build

dev.down:
\tdocker compose down -v

migrate:
\tdocker compose exec web python manage.py migrate

ingest.sample:
\tdocker compose exec web python manage.py ingest data/sample_docs

ask:
\tdocker compose exec web python manage.py ask "$(Q)" --tech "$(TECH)"

eval.quick:
\tdocker compose exec web python services/api/rag/evals/run_eval.py --quick

eval.full:
\tdocker compose exec web python services/api/rag/evals/run_eval.py

format:
\tdocker compose exec web ruff --fix .
\tdocker compose exec web black .

test:
\tdocker compose exec web pytest -q

build:
\tdocker compose build
