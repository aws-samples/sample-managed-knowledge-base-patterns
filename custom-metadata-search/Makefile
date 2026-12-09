PY_SOURCES := scripts data tests infra/functions conftest.py
# The scripts, the dataset generator, and the Lambda handler are top-level modules.
PY_PATHS := scripts:data:infra/functions/demo_user_password

.PHONY: install lint test synth

install:
	uv sync --frozen
	cd infra && npm ci
	cd backend && npm ci
	cd frontend && npm ci

lint:
	uv run --frozen ruff check $(PY_SOURCES)
	uv run --frozen ruff format --check $(PY_SOURCES)
	MYPYPATH=$(PY_PATHS) uv run --frozen mypy --strict --python-version 3.10 $(PY_SOURCES)
	cd infra && npx tsc
	cd backend && npm run lint && npm run typecheck
	cd frontend && npm run lint && npm run typecheck

test:
	uv run --frozen pytest tests
	cd infra && npm test
	cd backend && npm test
	cd frontend && npm test

# Synthesizes the app as cdk deploy would, through bin/app.ts and cdk.json,
# without deploying. It builds the web app and the web function, and cdk-nag
# fails it on any unacknowledged finding.
synth:
	cd infra && npx cdk synth --quiet
