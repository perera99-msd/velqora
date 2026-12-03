# VELQORA Isolated Key Broker (`key-broker/`)

> **Track Owner:** Track 1 (Security, Vault & Infrastructure)
> **Trust Zone:** Zone 4 — Internal-Only Service (ZERO public ingress; exclusive Cloud KMS IAM & `velqora_broker` DB access)

## Security Invariants

1. **No Public Ingress:** Exposed strictly on internal `vault_net` (never bound to host/edge load balancers).
2. **Envelope Encryption:** Non-exportable KMS root key wraps per-user 256-bit DEKs; AES-256-GCM ciphertexts bind `AAD = user_id || provider_id || key_id`.
3. **Runtime Hardening:** Disables process core dumps (`RLIMIT_CORE=0` on POSIX), uses constant-time token comparisons (`hmac.compare_digest`), and enforces `KEY_BROKER_KILL_SWITCH`.
4. **Zero Chat/RAG Access:** Uses `velqora_broker` database role which has zero privileges on `app.*` tables.
