-- VELQORA Sprint 0 PostgreSQL Role & Schema Isolation Bootstrap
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
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'velqora_app') THEN
    CREATE ROLE velqora_app LOGIN PASSWORD 'CHANGE_ME_LOCAL_ONLY';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'velqora_broker') THEN
    CREATE ROLE velqora_broker LOGIN PASSWORD 'CHANGE_ME_LOCAL_ONLY';
  END IF;
END
$$;

-- Migrator owns schemas during Alembic runs
ALTER SCHEMA app OWNER TO velqora_migrator;
ALTER SCHEMA vault OWNER TO velqora_migrator;

-- Gateway role (velqora_app): access ONLY to app schema, ZERO access to vault
GRANT USAGE ON SCHEMA app TO velqora_app;
REVOKE ALL ON SCHEMA vault FROM velqora_app;
REVOKE ALL ON SCHEMA vault FROM PUBLIC;

-- Key Broker role (velqora_broker): access ONLY to vault schema, ZERO access to app
GRANT USAGE ON SCHEMA vault TO velqora_broker;
REVOKE ALL ON SCHEMA app FROM velqora_broker;
REVOKE ALL ON SCHEMA app FROM PUBLIC;

-- Default privileges for tables created by velqora_migrator in Sprint 1+
ALTER DEFAULT PRIVILEGES FOR ROLE velqora_migrator IN SCHEMA app
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO velqora_app;

ALTER DEFAULT PRIVILEGES FOR ROLE velqora_migrator IN SCHEMA vault
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO velqora_broker;

-- Sprint 1+ Alembic tables MUST enable & force RLS on tenant-owned tables:
--   ALTER TABLE app.rag_chunks ENABLE ROW LEVEL SECURITY;
--   ALTER TABLE app.rag_chunks FORCE ROW LEVEL SECURITY;
--   CREATE POLICY rag_chunks_tenant_isolation ON app.rag_chunks
--     USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);
