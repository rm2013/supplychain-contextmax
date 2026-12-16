.PHONY: install install-dev test lint typecheck coverage run offline eval eval-offline eval-live benchmark dataset docker

PYTHON ?= python
# Approximate packet size used by `make benchmark`.
BENCH_TOKENS ?= 1000000

install:
	$(PYTHON) -m pip install -r requirements.txt

install-dev:
	$(PYTHON) -m pip install -r requirements.txt -r requirements-dev.txt

test:
	$(PYTHON) -m pytest -q

lint:
	ruff check .
	ruff format --check .

typecheck:
	mypy src scripts

coverage:
	$(PYTHON) -m pytest --cov=src --cov-report=term-missing --cov-fail-under=60

run:
	uvicorn src.app:app --reload --port 8000

offline:
	SUBQ_OFFLINE=1 uvicorn src.app:app --reload --port 8000

eval:
	$(PYTHON) -m scripts.run_eval

eval-offline:
	SUBQ_OFFLINE=1 $(PYTHON) -m scripts.run_eval --live --stage1

eval-live:
	$(PYTHON) -m scripts.run_eval --live --stage1

# Lightweight scale check: time dataset generation + full packet assembly.
# This measures plumbing, not model quality (see docs/evaluation.md).
benchmark:
	$(PYTHON) scripts/benchmark_context.py --sizes $(BENCH_TOKENS)

dataset:
	$(PYTHON) -m scripts.generate_dataset --seed 42 --out data/synthetic_ops.json

docker:
	docker build -t supplychain-copilot .
	docker run --rm -p 8000:8000 supplychain-copilot
