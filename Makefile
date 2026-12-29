.PHONY: test lint fmt check help sync-finance tracker tracker-mfa check-deploy

PYTHON ?= python

test:  ## Run bot tests
	$(PYTHON) -m pytest telegram_bot/tests -q

lint:  ## Run ruff linter
	$(PYTHON) -m ruff check telegram_bot/ tools/

fmt:  ## Auto-format with ruff
	$(PYTHON) -m ruff format telegram_bot/ tools/
	$(PYTHON) -m ruff check --fix telegram_bot/ tools/

check: lint test  ## Run the CI checks
	$(PYTHON) -m ruff format --check telegram_bot/ tools/

tracker:  ## Start the tracker on 127.0.0.1:8791
	$(PYTHON) tools/tracker/server.py

tracker-mfa:  ## Start the tracker with temporary AWS credentials
	$(PYTHON) tools/tracker/server.py --mfa

check-deploy:  ## Compare local code against the deployed Lambda
	$(PYTHON) -m telegram_bot.scripts.check_deploy_drift

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*##' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-14s %s\n", $$1, $$2}'

OUT_DIR ?= $(CURDIR)/exports
sync-finance:  ## Export a read-only DynamoDB snapshot to OUT_DIR
	$(PYTHON) -m telegram_bot.scripts.export_snapshot --out-dir "$(OUT_DIR)"
