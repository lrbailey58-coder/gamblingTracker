#!/usr/bin/env bash
set -o errexit

pip install --upgrade uv
uv sync --frozen --no-dev
uv run python manage.py collectstatic --no-input
uv run python manage.py migrate
uv run python manage.py create_initial_superuser
