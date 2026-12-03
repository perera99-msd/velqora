# VELQORA — Security Breach & Incident Response Runbook

> **Document Owner:** Track 1 (Security, Vault & Infrastructure)
> **Activation:** Executed immediately upon any `SEV-1` / `SEV-2` security alert prior to or after launch.

---

## 1. Severity Classification

| Severity | Definition | Response SLA | Examples |
| :-: | :--- | :--- | :--- |
| **`SEV-1` (Critical)** | Confirmed or suspected compromise of KMS, Key Broker, vault ciphertext + DEKs, cross-tenant RAG leak, or sandbox escape | **15 min** triage / immediate containment | Key Broker decrypt-rate spike anomaly; secret detected in logs/telemetry; unauthorized `/internal/unwrap` caller |
| **`SEV-2` (High)** | Auth bypass, SSRF/XSS vector, infected file reaching user R2 prefix, or registry tampering blocked/discovered | **30 min** triage | Artifact CSP regression; ClamAV scanner offline with bypassed quarantine; `Test Key` abuse spike |
| **`SEV-3` (Medium)** | Upstream provider compromise, isolated dependency CVE without active exploit | **4 hours** | Compromised third-party provider domain; vulnerable npm/pip package |

---

## 2. Immediate Containment (`SEV-1` Vault / Key Broker Spike)

1. **Engage Emergency Key Broker Kill Switch:**
   - Set `KEY_BROKER_KILL_SWITCH=true` in runtime secrets / orchestration config and reload `key-broker/` pods immediately.
   - Effect: `key-broker/` refuses all `/internal/unwrap` operations immediately (`HTTP 503`), halting any further key decryption while preserving read-only health diagnostics.
2. **Revoke Active KMS IAM Bindings & Disable Root Key Version:**
   - Disable or schedule immediate access revocation on the compromised KMS IAM role/workload identity via cloud console/CLI.
   - Do **NOT** delete the KMS key until forensic correlation determines whether crypto-shredding vs. controlled re-wrap is required (unless an active exfiltration requires total destruction).
3. **Invalidate All User Sessions & Virtual Keys:**
   - Flush active session store keys in Redis and revoke active `vq_` virtual key hashes until root cause is patched.
4. **Isolate & Snapshot Forensics (No Destructive Overwrites):**
   - Preserve immutable append-only key audit logs (`add`, `test`, `use`, `delete`, `shred`), PostgreSQL WAL/PITR timestamps, WAF/edge logs, and container digests.

---

## 3. Eradication, Rotation & Recovery

1. **Patch Root Cause & Verify:** Deploy fix through `develop -> main` with mandatory regression test (e.g., Sentinel Secret-Leak test or Cross-Tenant RLS test).
2. **Forced KMS Master & Per-User DEK Rotation:**
   - Provision a new KMS root key version (`key_version + 1`).
   - Re-wrap affected DEKs (`dek_version + 1`) or—if plaintext exposure is suspected—invalidate compromised user keys (`status = "REVOKED_INCIDENT"`) and require users to re-enter fresh upstream keys.
3. **Restore Integrity Check:** Confirm `RLIMIT_CORE=0`, zero secrets in logs/Sentry, and clean Trivy/Gitleaks scans before disabling `KEY_BROKER_KILL_SWITCH`.

---

## 4. User Breach Notification Template (BYOK-Specific)

Because VELQORA stores users' third-party provider API keys, **any `SEV-1` incident with potential key exposure MUST instruct users to revoke and regenerate their upstream provider keys immediately**:

> **Subject:** [URGENT] Security Notice — Action Required: Rotate Your Connected AI Provider API Keys
>
> On `[DATE/TIME UTC]`, VELQORA detected unauthorized activity affecting `[SCOPE]`. At `[CONTAINMENT TIME UTC]`, we activated our Key Broker kill-switch, revoked active sessions, and isolated the affected service.
>
> **What You Should Do Immediately:**
> 1. Sign in to your AI providers (e.g., Google AI Studio, Groq, OpenRouter, Cloudflare, Z.ai, NVIDIA NIM, or any Tier 3–4 provider you connected) and **revoke/delete** the API keys previously stored in VELQORA.
> 2. If you want to permanently shred all encrypted key records inside VELQORA, use **Settings -> Key Vault -> Delete All My Keys (Crypto-Shred)**.
> 3. Generate fresh API keys only after receiving our all-clear notice at `[STATUS_URL]`.
>
> **What Happened & What We Are Doing:** `[SUMMARY + REMEDIATION + CONTACT]`.

---

## 5. Post-Mortem Checklist (Within 72 Hours)

- [ ] Complete timeline from initial anomaly to containment and full recovery.
- [ ] Update `docs/THREAT_MODEL_STRIDE.md` with any newly discovered vector.
- [ ] Add permanent automated regression test in `tests/security/`.
- [ ] Verify immutable audit log integrity and regulatory notification obligations (`LEGAL_AND_COMPLIANCE_SPEC.md`).
