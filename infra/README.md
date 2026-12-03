# VELQORA Infrastructure (`infra/`)

> **Track Owner:** Track 1 (Security, Vault & Infrastructure)

## Contents

- `docker-compose.local.yml`: Local development stack running `postgres` (`pgvector:pg16`), `redis` (`7-alpine`), `mock-server`, `api`, and isolated `key-broker` across segmented Docker networks (`edge_net` and internal `vault_net`).
- `postgres/init-roles.sql`: Initializes `vector` (`pgvector`) + `pgcrypto` extensions, separates `app` and `vault` schemas, and creates least-privilege roles (`velqora_migrator`, `velqora_app`, `velqora_broker`).
- `k6/README.md`: Sprint 6 SSE load & soak test guide.

## Local Usage

```bash
make up
make down
```
