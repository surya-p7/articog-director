.PHONY: install dev test lint fmt typecheck run docker
install:
	pip install -e ".[dev,anthropic,openai]"
run:
	uvicorn director.main:app --reload --port 8000
test:
	pytest -q
lint:
	ruff check src tests
fmt:
	ruff check --fix src tests && ruff format src tests
typecheck:
	mypy src
docker:
	docker compose up --build
