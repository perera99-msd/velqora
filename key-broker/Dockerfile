FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN groupadd --system velqora_broker && useradd --system --gid velqora_broker --create-home velqora_broker

COPY pyproject.toml ./
RUN pip install --no-cache-dir fastapi "opentelemetry-api>=1.30.0,<1.46.0" "uvicorn[standard]" pydantic pydantic-settings cryptography boto3 httpx redis "sqlalchemy[asyncio]" asyncpg

COPY . .
RUN chown -R velqora_broker:velqora_broker /app

USER velqora_broker

EXPOSE 8010

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8010"]
