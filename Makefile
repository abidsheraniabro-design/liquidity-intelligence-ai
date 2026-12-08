.PHONY: help install dev test run backtest smoke docker docker-run clean

help:
	@echo "Targets:"
	@echo "  install    install production dependencies"
	@echo "  dev        install production + test dependencies into a venv"
	@echo "  test       run the pytest suite (no network needed)"
	@echo "  run        run the API + dashboard on :8000"
	@echo "  backtest   CLI backtest (SYMBOL=BTCUSDT BARS=2000)"
	@echo "  smoke      live end-to-end API/WebSocket check (network)"
	@echo "  docker     build the container image"
	@echo "  docker-run run it with docker compose"
	@echo "  clean      remove caches and local audit data"

install:
	python -m pip install -r requirements.txt

dev:
	python -m pip install -r requirements-dev.txt

test:
	pytest -q

run:
	uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload

SYMBOL ?= BTCUSDT
BARS ?= 2000
backtest:
	python scripts/backtest.py --symbol $(SYMBOL) --bars $(BARS)

smoke:
	python scripts/smoke_test.py --symbol $(SYMBOL)

docker:
	docker build -t liquidity-intelligence-ai:local .

docker-run:
	docker compose up --build

clean:
	rm -rf .pytest_cache .coverage htmlcov
	find . -name "__pycache__" -type d -prune -exec rm -rf {} +
	rm -f data/*.db data/*.db-* data/*.sqlite*
