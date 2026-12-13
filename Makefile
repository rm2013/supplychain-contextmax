.PHONY: install test run offline eval dataset docker

install:
	pip install -r requirements.txt pytest

test:
	python -m pytest -q

run:
	uvicorn src.app:app --reload --port 8000

offline:
	SUBQ_OFFLINE=1 uvicorn src.app:app --reload --port 8000

eval:
	python -m scripts.run_eval

dataset:
	python -m scripts.generate_dataset --seed 42 --out data/synthetic_ops.json

docker:
	docker build -t supplychain-copilot .
	docker run --rm -p 8000:8000 supplychain-copilot
