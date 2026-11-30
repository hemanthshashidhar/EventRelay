.PHONY: setup up down migrate demo recovery bench check test
setup:
	python3 scripts/setup.py
up: setup
	docker compose up --build -d --wait api receiver worker
down:
	docker compose down
migrate:
	docker compose run --rm migrate alembic upgrade head
demo:
	python3 scripts/demo.py
recovery:
	python3 scripts/demo.py --recover
bench:
	python3 scripts/benchmark.py
check:
	ruff check .
	ruff format --check .
	mypy eventrelay
test:
	python -m pytest --cov=eventrelay --cov-report=term-missing
.PHONY: verify
verify: setup
	docker compose --profile tools run --build --rm checks
