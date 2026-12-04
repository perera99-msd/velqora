FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN groupadd --system velqora && useradd --system --gid velqora --create-home velqora

COPY pyproject.toml ./
RUN pip install --no-cache-dir fastapi "opentelemetry-api>=1.30.0,<1.46.0" "uvicorn[standard]" "pydantic[email]" pydantic-settings "sqlalchemy[asyncio]" asyncpg "psycopg[binary]" alembic redis httpx cryptography argon2-cffi pyotp webauthn jsonschema pyyaml

COPY . .
RUN chown -R velqora:velqora /app

USER velqora

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
