# VELQORA — Security Breach & Incident Response Runbook

> **Document Owner:** Track 1 (Security, Vault & Infrastructure)
> **Cross-References:** [`docs/SECURITY.md`](SECURITY.md), [`docs/THREAT_MODEL_STRIDE.md`](THREAT_MODEL_STRIDE.md), [`docs/LEGAL_AND_COMPLIANCE_SPEC.md`](LEGAL_AND_COMPLIANCE_SPEC.md), [`scripts/verify_restore_drill.py`](../scripts/verify_restore_drill.py)
> **Activation:** Executed immediately upon any `SEV-1` / `SEV-2` security alert triggered by `AlertDispatcher`, `velqora_key_broker_decrypt_total` anomaly detection, Gitleaks/Trivy, or external disclosure.

---

## 1. Severity Classification & Initial Triage

| Severity | Definition | Response SLA | Examples |
| :-: | :--- | :--- | :--- |
| **`SEV-1` (Critical)** | Confirmed or suspected compromise of KMS CMK, `key-broker/`, vault ciphertext + DEKs, auth signing keys, cross-tenant RLS/RAG leak, R2 exposure, or Zone 5 sandbox escape | **15 min** triage / immediate containment | Key Broker decrypt-rate spike anomaly (`AlertDispatcher`); secret detected in logs/telemetry; unauthorized `/internal/v1/*` caller; confirmed cross-tenant row exposure |
| **`SEV-2` (High)** | Auth/CSRF bypass, SSRF/XSS vector, infected file bypassing ClamAV quarantine, abused user account, or registry tampering blocked/discovered | **30 min** triage | Zone 2 Artifact CSP regression; ClamAV offline with unscanned R2 access; `Test Key` or `uah_...` brute-force spike |
| **`SEV-3` (Medium)** | Upstream provider compromise, isolated dependency CVE without active exploit, or silent canary deprecation (`410`) | **4 hours** | Compromised third-party provider domain; vulnerable `pip`/`npm` package caught by `pip-audit` / `npm audit` |

**Immediate Triage Actions (T+0 to T+15 min):**
1. Inspect `GET /v1/ops/telemetry` and `GET /metrics` (ops/admin role) for `velqora_key_broker_decrypt_total`, `velqora_failover_rate`, and active `AlertDispatcher` warnings.
2. Correlate `X-Request-ID` and W3C `traceparent` spans across Zone 3 (`api/`) and Zone 4 (`key-broker/`) structured JSON logs.
3. Freeze non-essential deployments and snapshot forensic state before mutating live credentials.

---

## 2. Scenario A — Suspected Key-Broker / KMS Compromise (`SEV-1`)

1. **Engage Emergency Key-Broker Kill Switch (Immediate Halt):**
   - Execute ops/admin endpoint `POST /v1/admin/kill-switch`:
     ```json
     {
       "global_decrypt_disabled": true,
       "disabled_providers": [],
       "reason": "SEV-1 containment: suspected key-broker or KMS anomaly"
     }
     ```
   - Alternatively, for single-provider upstream compromise, set `"global_decrypt_disabled": false` and list the provider ID in `"disabled_providers": ["<provider_id>"]`.
   - As defense-in-depth at the infrastructure layer, set `KEY_BROKER_KILL_SWITCH=true` in runtime secrets and reload `key-broker/` instances.
   - **Verified Effect:** `key-broker/` immediately rejects `unwrap_for_call` with `HTTP 503 kill_switch_active`, while `AutoRouter` skips kill-switched providers in Zone 3.
2. **Revoke Active KMS IAM Bindings & Disable Compromised CMK Version:**
   - Revoke or disable the IAM workload identity / role bound to `key-broker/` in Cloud KMS.
   - Disable (do **NOT** immediately schedule-delete) the compromised CMK key version until forensic analysis confirms whether controlled DEK re-wrapping (`dek_version + 1`) or full crypto-shredding is required.
3. **Suspend Abusive Accounts & Invalidate Sessions / Virtual Keys:**
   - Suspend implicated accounts via `POST /v1/admin/users/{user_id}/suspend` with incident reason; authenticated sessions and `Authorization: Bearer uah_...` keys fail closed immediately with `HTTP 403 account_suspended`.
   - Flush active sessions in Redis / PostgreSQL `app.sessions` and revoke affected `app.virtual_api_keys` hashes.
4. **Preserve Immutable Forensics:**
   - Export immutable `vault.key_audit_log` rows (`add`, `test`, `use`, `delete`, `shred`), Neon PostgreSQL WAL/PITR LSN timestamps, WAF logs, and image digests (never logging plaintext keys or DEKs).
5. **Eradication, KMS CMK / DEK Rotation & Crypto-Shredding:**
   - Provision a new KMS root CMK version (`key_version + 1`).
   - Re-wrap unaffected DEKs (`dek_version + 1`) OR trigger full crypto-shredding (`DELETE /v1/keys/shred-all` or `POST /v1/account/delete` for affected tenants, permanently destroying wrapped DEKs so residual backups are unrecoverable).
   - Verify `RLIMIT_CORE=0`, run `scripts/verify_restore_drill.py` + `tests/security/test_secret_leak.py` + `tests/security/test_gdpr_and_crypto_shred.py`, then clear `/v1/admin/kill-switch` once patched.
6. **Notify Affected Users to Rotate Upstream Provider Keys:** Use Template 1 in Section 6 immediately.

---

## 3. Scenario B — Session, CSRF, or Service-Auth Signing Key Compromise (`SEV-1`)

1. **Rotate Cryptographic Signing Keys:**
   - Generate a fresh Ed25519 internal service-auth keypair (`scripts/gen_service_keypair.py`) for Zone 3 -> Zone 4 `key-broker/` bearer assertions; roll public key to `key-broker/` first, then private key to `api/`, then remove the compromised public key.
   - Rotate session token HMAC/cookie signing keys, CSRF secret (`csrf_secret`), and TOTP encryption key (re-encrypting `app.totp_secrets` under the new versioned key).
2. **Global Session & Virtual Key Invalidation:**
   - Invalidate all active rows in `app.sessions` and clear Redis session/reauth caches so every user session requires fresh login.
   - Revoke exposed `app.virtual_api_keys` (`revoked_at = now()`) and instruct developers to re-mint `uah_...` keys after step-up re-authentication.
3. **Enforce MFA & Step-Up Re-Authentication:**
   - Require fresh TOTP MFA / WebAuthn passkey verification on next login (`mfa_verified = true`) and validate that sensitive vault/export/delete routes enforce 5-minute step-up `X-Reauth-Token` (`403 reauth_required`).

---

## 4. Scenario C — Tenant Data / Private R2 Exposure & Recovery (`SEV-1` / `SEV-2`)

1. **Containment & Takedown:**
   - Immediately suspend abusive or compromised accounts via `POST /v1/admin/users/{user_id}/suspend`.
   - Execute rapid R2 asset takedown via `POST /v1/media/{asset_id}/report` (`takedown_immediately=true`) or direct R2 prefix purge, deleting affected `users/{user_id}/...` and `quarantine/{user_id}/...` objects.
   - Rotate Cloudflare R2 SigV4 access keys and update WAF/signed-URL signing secrets (`<= 900s` TTL enforced).
2. **Tenant Isolation & Backup Verification:**
   - Audit `app.*` PostgreSQL tables (`pg_class.relrowsecurity` and `relforcerowsecurity`) to confirm `ENABLE + FORCE ROW LEVEL SECURITY` is intact and `broker_role` holds `REVOKE ALL` on `app.*`.
   - If database rollback/recovery is required, restore from a verified clean Neon PITR timestamp and execute:
     ```powershell
     python scripts/verify_restore_drill.py --mode live --database-url <RESTORED_DB_URL> --r2-endpoint <R2_URL> --r2-bucket <BUCKET>
     ```
     confirming `RPO <= 15 minutes` and `RTO <= 2 hours`.

---

## 5. GDPR 72-Hour Regulator & Data Subject Notification Timeline

When an incident involves personal data (Article 33 & Article 34 GDPR), Track 1 and Compliance MUST adhere to the following clock starting from **awareness of the breach (`T+0h`)**:

| Milestone | Deadline | Required Action |
| :--- | :---: | :--- |
| **Detection & Containment** | `T+0h` to `T+1h` | Classify severity, trigger `POST /v1/admin/kill-switch` / `POST /v1/admin/users/{user_id}/suspend` as needed, preserve logs/PITR timestamps. |
| **Scope & Data Inventory** | `T+1h` to `T+12h` | Determine affected `user_id` count, data categories (emails, chat threads, RAG metadata, R2 assets, vault metadata), and whether encrypted keys remained wrapped under uncompromised KMS CMK. |
| **Legal & Impact Assessment** | `T+12h` to `T+24h` | Assess risk to data subjects' rights and freedoms; draft supervisory authority dossier (nature of breach, DPO/security contact `security@velqora.dev`, likely consequences, containment/crypto-shredding measures taken). |
| **User Early-Warning Notice** | `T+24h` to `T+48h` | If `SEV-1` BYOK key exposure or high risk to users exists, dispatch **Template 1** / **Template 2** notifications without undue delay (Article 34). |
| **Supervisory Authority Filing** | **No later than `T+72h`** | Submit formal Article 33 GDPR breach notification (or initial phased filing if forensic investigation continues) with documented remediation & restore drill evidence. |
| **Post-Mortem & Regression Gate** | Within `T+72h` | Update `docs/THREAT_MODEL_STRIDE.md`, add permanent regression tests under `tests/security/`, and archive signed incident dossier. |

---

## 6. User Notification Email Templates

### Template 1 — BYOK Upstream API Key Rotation Notice (Key Vault / Broker Incident)

> **Subject:** [URGENT] VELQORA Security Notice — Action Required: Rotate Your Connected AI Provider API Keys
>
> On `[DATE/TIME UTC]`, VELQORA detected unauthorized activity affecting `[COMPONENT / SCOPE]`. At `[CONTAINMENT TIME UTC]`, our security team activated the Key-Broker kill switch (`POST /v1/admin/kill-switch`), revoked active sessions and developer virtual keys, and isolated the affected service.
>
> **Why you are receiving this:** VELQORA uses Zero-Trust BYOK envelope encryption and never shares your keys, but out of an abundance of caution we instruct all potentially affected users to rotate upstream credentials immediately.
>
> **What You Should Do Immediately:**
> 1. Sign in to each AI provider dashboard you connected (e.g., Google AI Studio, Groq, OpenRouter, Cloudflare, Z.ai, NVIDIA NIM, Anthropic, OpenAI, or other Tier 3–4 providers) and **revoke/delete** the API keys previously stored in VELQORA.
> 2. If you generated any VELQORA Virtual Developer Keys (`uah_...`), assume old tokens are revoked; re-create them only after our all-clear notice.
> 3. Optionally execute a permanent crypto-shred inside **Settings -> Key Vault -> Delete All My Keys** (`DELETE /v1/keys/shred-all`) or full account crypto-shred deletion (`POST /v1/account/delete`).
> 4. Generate fresh upstream API keys only after checking status updates at `https://velqora.dev/status` (`GET /v1/status`).
>
> **Summary & Contact:** `[INCIDENT SUMMARY]`. Contact [`security@velqora.dev`](mailto:security@velqora.dev) with any questions.

### Template 2 — GDPR Personal Data Incident Notice (Article 34)

> **Subject:** Important Security Notification Regarding Your VELQORA Account
>
> We are writing to inform you of a security incident discovered on `[DATE/TIME UTC]` and contained on `[CONTAINMENT TIME UTC]`.
>
> - **Categories of Data Potentially Affected:** `[e.g., account email address / workspace metadata / uploaded file metadata; note whether encrypted vault keys remained uncompromised]`.
> - **Measures We Have Taken:** `[Containment steps: session revocation, R2 credential rotation, Force-RLS verification, restore drill validation]`.
> - **Recommended Actions for You:** Sign in with a fresh session, verify your active sessions and MFA devices, and review or export your account data via **Settings -> Privacy -> Export Data (`POST /v1/account/export`)** or delete and crypto-shred your account via **Delete Account (`POST /v1/account/delete`)**.
> - **Contact & Supervisory Rights:** Reach our security and privacy team at [`security@velqora.dev`](mailto:security@velqora.dev).
