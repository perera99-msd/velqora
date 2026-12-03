# ADR-004: Vector Store (`pgvector`), Tenant Isolation & PostgreSQL RLS Roles

- **Status:** `Accepted`
- **Track Owners:** Track 1 (Security & Infra) & Track 2 (Gateway & RAG)
- **Sprint Target:** Sprint 0 Baseline -> Sprint 1 & Sprint 5 Enforcement

---

## 1. Context

VELQORA requires persistent relational storage (users, threads, messages, async jobs, audit logs), isolated encrypted key storage (`vault`), and high-dimensional vector similarity search for Agent #6 (**Deep Research & Document RAG**). Splitting vectors into a separate external vector SaaS adds network hops, cost, and tenant-sync drift.

---

## 2. Decision

Adopt **Neon PostgreSQL 16 with `pgvector`** as the unified relational + vector store, protected by **defense-in-depth multi-layer tenant isolation**:

### A. Least-Privilege Database Roles (`infra/postgres/init-roles.sql`)

| Role | Schema Privileges | Restrictions |
| :--- | :--- | :--- |
| `velqora_migrator` | Owner / DDL on `app` and `vault` | Used ONLY by CI/CD Alembic migrations, never by runtime pods |
| `velqora_app` | `SELECT, INSERT, UPDATE, DELETE` on `app.*` (chats, files, `pgvector` chunks, jobs) | **ZERO** privileges on `vault.*` (cannot `SELECT` wrapped DEKs or key ciphertexts) |
| `velqora_broker` | `SELECT, INSERT, UPDATE, DELETE` on `vault.*` + `INSERT`-only on audit log | **ZERO** privileges on `app.*` (cannot read chats, files, or RAG chunks) |

### B. Mandatory Dual-Layer `pgvector` Tenant Isolation

1. **Application Layer:** Every SQLAlchemy / `pgvector` similarity query MUST include a parameterized `WHERE user_id = :current_user_id` predicate.
2. **Database RLS Layer:** All tenant-scoped tables in `app` and `vault` enable `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` with policies checking:
   ```sql
   user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
   ```
   A missing `app.current_user_id` session variable fails closed (returns zero rows).
3. **Indexing & Verification:** HNSW indexes on `embedding vector_cosine_ops` combined with `user_id` filtering; verified in Sprint 5 via automated cross-tenant CI tests proving User A can never retrieve User B's chunks.

---

## 3. Consequences

- **Positive:** Eliminates external vector DB sync bugs, guarantees atomic deletion during GDPR account removal, and enforces cryptographic + SQL-role separation between Zone 3 (`api/`) and Zone 4 (`key-broker/`).
- **Tradeoff:** Connection pooling (e.g., Neon PgBouncer) must use transaction-scoped `SET LOCAL app.current_user_id = ...` inside `BEGIN ... COMMIT` blocks so session variables never bleed across pooled connections.
