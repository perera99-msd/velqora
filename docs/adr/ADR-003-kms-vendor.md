# ADR-003-kms-vendor: AWS KMS Root Key Selection & Local KMS Architecture

- **Status:** `Accepted — Sprint 1 Part B`
- **Track Owner:** Track 1 (Security, Vault & Infrastructure)
- **Extends:** [ADR-003: Cloud KMS Vendor Selection & Envelope Encryption Spec](ADR-003-kms-and-envelope-encryption.md)

---

## 1. Decision Summary

VELQORA selects **AWS KMS** as the authoritative non-exportable root key provider for envelope encryption inside Trust Zone 4 (`key-broker/`), abstracted behind a clean `KmsProvider` Python protocol with two concrete implementations:

1. **`AwsKmsProvider`:** Calls AWS KMS `Encrypt` and `Decrypt` using IAM/OIDC workload identity attached **exclusively** to the isolated `key-broker/` service, binding `EncryptionContext={"service": "velqora-key-broker", "key_version": str(key_ref.key_version)}`.
2. **`LocalKmsProvider`:** Targets the `nsmithuk/local-kms` Docker container (`http://local-kms:8080`) over an internal-only Docker network (`kms_net`) using the standard AWS KMS HTTP protocol (`boto3`), enabling deterministic local development and CI integration tests without AWS cloud credentials or billing.

Runtime selection is governed strictly by `KMS_PROVIDER=aws|local`, with **`local` as the safe default**.

---

## 2. Cryptographic & Isolation Design

- **`KmsProvider` Interface:**
  - `wrap(dek: bytes, key_ref: KeyRef) -> bytes`
  - `unwrap(wrapped: bytes, key_ref: KeyRef) -> bytes`
  - `KeyRef(kms_key_id, key_version)` identifies both the KMS CMK alias/ARN and integer `key_version`.
- **Per-User DEKs & AES-256-GCM:**
  - Each user gets one random 256-bit DEK wrapped by KMS (`vault.user_deks`).
  - Each provider API key is encrypted with AES-256-GCM using a fresh 96-bit random `os.urandom(12)` nonce and canonical length-prefixed AAD (`velqora:vault:aad:v1` + big-endian uint32 length-prefixed `(user_id, provider_id, key_id)`), preventing delimiter ambiguity and cross-row ciphertext swapping.
- **Zero-Downtime Key Rotation:**
  - Every `user_deks` and `vault_keys` row records `key_version` and `dek_version`.
  - When `KMS_CURRENT_KEY_VERSION` advances, old rows continue to decrypt seamlessly via their stored `key_version`, reads lazily re-wrap older DEKs onto the current version, and `key-broker/scripts/rewrap.py` provides an idempotent, resumable batch migration script.
- **Service-to-Service Auth & Anti-Replay:**
  - `api/` authenticates to `key-broker/` using short-lived (`exp <= 60s`) Ed25519 tokens (`aud=key-broker`, `sub=api`, scoped to `store|replace|unwrap|delete|shred`, unique `jti` tracked in Redis).
- **Crypto-Shredding & Anomaly Detection:**
  - `POST /internal/v1/users/{user_id}/shred` atomically destroys `wrapped_dek`, deletes all `vault_keys` rows, marks `key_metadata` rows `deleted`, and writes an immutable `'shred'` row to `vault.key_audit_log`.
  - Sliding-window Redis counters detect per-user and global decrypt-rate anomalies via `AlertSink` (`log` + webhook).

---

## 3. Why AWS KMS Over Alternatives

- Native IAM role / GitHub OIDC isolation guarantees `api/` and `web/` never hold KMS permissions.
- Deterministic local parity via `nsmithuk/local-kms` using identical `boto3` request/response serialization and `EncryptionContext` enforcement.
- FIPS 140-3 HSM-backed non-exportable root keys with clean key-version rotation support.
