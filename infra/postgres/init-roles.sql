-- VELQORA PostgreSQL Role & Schema Isolation Bootstrap
-- Owner: Track 1 (Security, Vault & Infrastructure)
-- Reference: docs/adr/ADR-004-vector-store-and-rls.md

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Separate schemas enforcing Zone 3 (app) vs Zone 4 (vault) blast-radius isolation
CREATE SCHEMA IF NOT EXISTS app;
CREATE SCHEMA IF NOT EXISTS vault;

-- Least-privilege database roles (replace CHANGE_ME_LOCAL_ONLY via secret manager in Staging/Prod)
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'velqora_migrator') THEN
    CREATE ROLE velqora_migrator LOGIN PASSWORD 'CHANGE_ME_LOCAL_ONLY';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'web_role') THEN
    CREATE ROLE web_role LOGIN PASSWORD 'CHANGE_ME_LOCAL_ONLY';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'broker_role') THEN
    CREATE ROLE broker_role LOGIN PASSWORD 'CHANGE_ME_LOCAL_ONLY';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'velqora_app') THEN
    CREATE ROLE velqora_app LOGIN PASSWORD 'CHANGE_ME_LOCAL_ONLY' IN ROLE web_role;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'velqora_broker') THEN
    CREATE ROLE velqora_broker LOGIN PASSWORD 'CHANGE_ME_LOCAL_ONLY' IN ROLE broker_role;
  END IF;
END
$$;

-- Migrator owns schemas during Alembic runs (needs CREATE on public in PG15+ for alembic_version
-- and CREATE on the database so CREATE SCHEMA IF NOT EXISTS succeeds in PG16).
ALTER SCHEMA app OWNER TO velqora_migrator;
ALTER SCHEMA vault OWNER TO velqora_migrator;
GRANT USAGE, CREATE ON SCHEMA public TO velqora_migrator;
DO $$
BEGIN
  EXECUTE format('GRANT CREATE ON DATABASE %I TO velqora_migrator', current_database());
END
$$;

-- Web / API gateway role: full access to app schema, metadata-only SELECT on vault (granted per-table in Alembic)
GRANT USAGE ON SCHEMA app TO web_role, velqora_app;
GRANT USAGE ON SCHEMA vault TO web_role, velqora_app;
REVOKE ALL ON SCHEMA app FROM PUBLIC;
REVOKE ALL ON SCHEMA vault FROM PUBLIC;

-- Key Broker role: ZERO access to app schema
GRANT USAGE ON SCHEMA vault TO broker_role, velqora_broker;
REVOKE ALL ON SCHEMA app FROM broker_role, velqora_broker;
