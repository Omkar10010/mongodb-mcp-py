# =============================================================================
# mongodb-mcp-py — developer Makefile
# Run `make help` for the list.
# =============================================================================

.DEFAULT_GOAL := help
.PHONY: help install sync lock test test-unit test-integration lint typecheck security audit licenses sbom run-stdio run-http clean ci

PYTHON ?= python3.12
UV     ?= uv

help:
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-22s\033[0m %s\n", $$1, $$2}'

install: ## Install runtime + dev deps via uv
	$(UV) sync --all-extras

sync: install ## Alias for install

lock: ## Re-resolve and write uv.lock
	$(UV) lock

test: ## Run all tests with coverage
	$(UV) run pytest

test-unit: ## Run unit tests only
	$(UV) run pytest -m unit

test-integration: ## Run integration tests (requires Docker)
	$(UV) run pytest -m integration

lint: ## Ruff lint + format check
	$(UV) run ruff check src tests
	$(UV) run ruff format --check src tests

typecheck: ## mypy --strict
	$(UV) run mypy src tests

security: ## bandit + custom AC-C1 grep gate
	$(UV) run bandit -r src -c pyproject.toml
	@./scripts/check_no_destructive.sh

audit: ## pip-audit on the locked dependency tree
	$(UV) run pip-audit --strict

licenses: ## License inventory (CI: should not introduce new copyleft)
	$(UV) run pip-licenses --format=markdown --with-urls

sbom: ## Generate CycloneDX SBOM
	$(UV) run cyclonedx-py environment --output-file sbom.json

run-stdio: ## Run the server on stdio (local dev)
	$(UV) run python -m mongodb_mcp_py

run-http: ## Run the server on Streamable HTTP
	MDB_MCP_TRANSPORT=http $(UV) run python -m mongodb_mcp_py

ci: lint typecheck test security audit ## Full CI gate

clean: ## Remove caches and build artifacts
	rm -rf build dist *.egg-info .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov coverage.xml sbom.json
	find . -type d -name __pycache__ -exec rm -rf {} +
