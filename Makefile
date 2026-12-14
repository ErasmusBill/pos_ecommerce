.PHONY: up down build logs migrate makemigrations test dev worker shell

up:
	docker compose up -d --build

down:
	docker compose down

build:
	docker compose build

logs:
	docker compose logs -f

migrate:
	docker compose exec api alembic upgrade head

makemigrations:
	uv run alembic revision --autogenerate -m "$(m)"

test:
	uv run pytest -v

dev:
	uv run fastapi dev main.py

worker:
	uv run celery -A common.celery_app worker --loglevel=info

shell:
	docker compose exec api sh
