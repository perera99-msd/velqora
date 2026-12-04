FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN groupadd --system velqora_mock && useradd --system --gid velqora_mock --create-home velqora_mock

COPY pyproject.toml ./
RUN pip install --no-cache-dir fastapi "opentelemetry-api>=1.30.0,<1.46.0" "uvicorn[standard]" pydantic

COPY . .
RUN chown -R velqora_mock:velqora_mock /app

USER velqora_mock

EXPOSE 8090

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090"]
