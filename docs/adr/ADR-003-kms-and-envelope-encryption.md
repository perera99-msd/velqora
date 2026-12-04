# ADR-003: Cloud KMS Vendor Selection & Zero-Trust Envelope Encryption Spec

- **Status:** `Accepted` (Vendor locked to AWS KMS + `nsmithuk/local-kms` in [ADR-003-kms-vendor](ADR-003-kms-vendor.md))
- **Track Owner:** Track 1 (Security, Vault & Infrastructure)
- **Sprint Target:** Sprint 1 (`S1-02`)

---

## 1. Context

VELQORA stores user-provided third-party API keys (`gsk_`, `sk-`, `AIza`, `nvapi-`, etc.). A database dump, application pod compromise, or row-swapping SQL attack must NEVER allow an attacker to recover user API keys in bulk or impersonate another user's keys.

---

## 2. KMS Options Evaluated

| Criterion | AWS KMS | GCP Cloud KMS | Azure Key Vault (Managed HSM / Keys) |
| :--- | :--- | :--- | :--- |
| **Non-Exportable Root Key** | Yes (FIPS 140-3 HSM-backed) | Yes | Yes |
| **Workload Identity / GitHub OIDC** | Mature IAM Roles + IRSA / OIDC | Workload Identity Federation | Federated Credentials / Managed Identity |
| **Envelope Wrap/Unwrap Latency** | ~5–15 ms in-region | ~5–15 ms in-region | ~10–25 ms in-region |
| **Cost Profile** | `$1/key/month` + `$0.03 / 10,000` calls | `$0.06/key version/mo` + `$0.03 / 10,000` calls | Low per-key / per-10K ops |

**Recommendation:** Select **AWS KMS** or **GCP Cloud KMS** matching the primary compute region of `key-broker/` (co-located to minimize unwrap latency) via an abstract `KmsKeyWrapper` interface so cloud vendor binding is isolated to `key-broker/app/core/`.

---

## 3. Mandatory Envelope Encryption Specification

1. **Non-Exportable Root Key:** Master Key Encryption Key (KEK) resides exclusively inside Cloud KMS; `key-broker/` holds IAM `kms:Encrypt` / `kms:Decrypt` (or `GenerateDataKey`) permissions ONLY—never `api/` or `web/`.
2. **Per-User 256-Bit DEK:** Every user has a unique 256-bit Data Encryption Key (DEK) wrapped by the KMS root key (`wrapped_dek`, `key_version`, `dek_version`).
3. **AES-256-GCM + AAD Owner Binding:** Each API key is encrypted locally inside `key-broker/` using the unwrapped user DEK, fresh 96-bit random nonce, and mandatory Additional Authenticated Data:
   $$\text{AAD} = \text{user\_id} \parallel \text{provider\_id} \parallel \text{key\_id}$$
   Any attempt to copy ciphertext across user or provider rows fails GCM tag verification.
4. **Zero-Downtime Key Rotation:** `key_version` and `dek_version` on every row enable lazy re-wrapping on access and background batch rotation.
5. **True Crypto-Shredding:** `DELETE /v1/keys/shred-all` deletes the user's wrapped DEK and encrypted key rows inside an atomic transaction, rendering any historical DB backups permanently unreadable.
6. **Operational Hardening:** `RLIMIT_CORE=0`, `hmac.compare_digest` for internal service tokens, ephemeral in-memory plaintext lifetime for one call only, and per-user/global decrypt-rate anomaly alerts.

---

## 4. Consequences

- **Positive:** Compromise of PostgreSQL exposes only AAD-bound ciphertext + KMS-wrapped DEKs; compromise of `api/` cannot invoke KMS directly and is throttled by `key-broker/` anomaly limits.
- **Tradeoff:** Every provider call incurs one internal hop to `key-broker/`. Mitigated by co-locating `api/` and `key-broker/` in the same region/VPC and keeping DEK unwrap strictly scoped.
