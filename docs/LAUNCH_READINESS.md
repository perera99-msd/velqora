# VELQORA — Phase 1 & Phase 2 Launch Readiness Sign-Off Checklist

> **Document Owner:** Track 1 (Security & Infrastructure) & Track 4 (QA & Compliance)
> **Purpose:** Mandatory go/no-go verification gate across **Phase 1 (Internal Dogfooding)** and **Phase 2 (Public Free BYOK Launch)**.

---

## 1. Phase 1 — Internal Production Dogfooding Readiness

Phase 1 opens VELQORA to the internal engineering tracks using pooled free keys across all 8 specialized agents to harden failover, sandbox stability, and telemetry.

- [x] **All 5 Trust Zones Hardened & Segregated:**
  - **Zone 1 (`web/`):** Per-request nonce CSP (no `unsafe-inline` scripts), Cloudflare Turnstile, double-submit CSRF, `httpOnly`/`Secure`/`SameSite=Lax` cookies, light/dark WCAG 2.1 AA UI.
  - **Zone 2 (`usercontent.<domain>`):** Separate-origin `/artifact-viewer` enforcing `connect-src 'none'`, `frame-ancestors <APP_ORIGIN>`, and `<iframe sandbox="allow-scripts">` (zero `allow-same-origin`).
  - **Zone 3 (`api/`):** `EgressGuard` (`provider_id -> hostname` binding, private/link-local DNS IP blocking, `follow_redirects=False`), `AutoRouter` across 8 agents + Tiers 1–4, Redis circuit breakers, and `FORCE ROW LEVEL SECURITY` on all `app.*` tables.
  - **Zone 4 (`key-broker/`):** Zero public ingress (`vault_net` only), Cloud KMS envelope encryption (`AAD = user_id || provider_id || key_id`), `RLIMIT_CORE=0`, `hmac.compare_digest`, decrypt-rate anomaly alerts, and `broker_role` `REVOKE ALL` on `app.*`.
  - **Zone 5 (Sandbox & Scanning):** Air-gapped gVisor (`runsc`) Python/Pandas sandbox (`--network=none`, `--read-only`, `--cap-drop=ALL`, 15s hard timeout) and async ClamAV `zINSTREAM` quarantine pipeline before private R2 promotion.
- [x] **CI & Security Automation Gates Green:**
  - `.github/workflows/ci.yml`, `.github/workflows/security-scan.yml`, `.github/workflows/registry-validate.yml` green with third-party actions pinned by full commit SHA.
  - `validate_registry.py`, OpenAPI 3.1 contract validation (`docs/openapi/v1.yaml`), `ruff`, `pyright`, `pyrefly`, `pip-audit`, `gitleaks`, `tsc --noEmit`, Vitest, `axe-core`, and Playwright E2E passing.
  - `tests/security/test_secret_leak.py` proving zero API keys or `uah_...` tokens leak across logs, error payloads, or Sentry `before_send`.
- [x] **Observability, Canary & SSE Soak Verified:**
  - `GET /v1/status`, `GET /v1/quota/summary`, ops-only `GET /v1/ops/telemetry`, and `GET /metrics` active with `X-Request-ID` & W3C `traceparent` propagation.
  - `ProviderCanaryRunner` detecting `410` deprecations and `429`/`5xx` latency degradations without touching user vault keys.
  - Concurrent SSE load & soak suite (`tests/load/test_sse_load_and_soak.py`, `tests/load/sse_soak.js`) confirming bounded memory and zero leaked streams.
- [x] **Disaster Recovery & Incident Runbook Verified:**
  - `scripts/verify_restore_drill.py` passing (`RPO <= 15 minutes`, `RTO <= 2 hours`) across Alembic schema/RLS, vault DEK/ciphertext AAD decryption, and R2 manifest integrity.
  - Incident response procedures in [`docs/SECURITY_BREACH_RUNBOOK.md`](SECURITY_BREACH_RUNBOOK.md) mapped directly to `POST /v1/admin/kill-switch`, `POST /v1/admin/users/{user_id}/suspend`, `POST /v1/account/delete`, and KMS CMK rotation.

---

## 2. Phase 2 — Public Free BYOK Launch Readiness

Phase 2 opens public registration following completion of legal, GDPR, abuse, responsible disclosure, and third-party security audit gates.

- [x] **Self-Service GDPR Data Rights & Crypto-Shredding (`S7-02`):**
  - Step-up re-auth-gated `POST /v1/account/export` producing tenant-isolated `velqora-gdpr-export.zip` with masked key previews only.
  - Step-up re-auth-gated `POST /v1/account/delete` destroying DEKs in `key-broker/` first, purging R2 objects, deleting all tenant DB rows, revoking sessions, and writing zero-PII `crypto_shred_account` audit events.
- [x] **Admin Abuse Suspension & Key-Broker Emergency Kill Switch:**
  - Ops/admin-gated `POST /v1/admin/users/{user_id}/suspend|unsuspend` immediately blocking compromised/abusive sessions and `uah_...` virtual keys (`403 account_suspended`).
  - Ops/admin-gated `GET/POST /v1/admin/kill-switch` halting Zone 4 `unwrap_for_call` globally or per provider (`503 kill_switch_active`).
- [x] **Responsible Disclosure (`/.well-known/security.txt` & `docs/SECURITY.md`):**
  - RFC 9116 `/.well-known/security.txt` served cleanly on both Zone 1 (`web/`) and Zone 3 (`api/`) origins (`Contact: mailto:security@velqora.dev`, future `Expires:`, `Policy:`, `Canonical:`).
  - Safe harbor, 24h/72h triage SLAs, and third-party upstream provider out-of-scope rules published in [`docs/SECURITY.md`](SECURITY.md).
- [x] **Legal, Privacy & Consent UI Pack (`S7-01`):**
  - Public `/legal/privacy`, `/legal/terms`, zero-dark-pattern `CookieConsentBanner`, and `/workspace/privacy` GDPR Export + Crypto-Shred Danger Zone live in `web/`.
- [x] **Admin Controls Console & Rapid Takedown (`S7-03`):**
  - Rapid R2 takedown (`POST /v1/media/{asset_id}/report`) plus `/workspace/admin` UI for Key-Broker emergency kill switch (`GET/POST /v1/admin/kill-switch`) and user account suspension (`POST /v1/admin/users/{user_id}/suspend|unsuspend`).
- [x] **Security Verification & Regression Coverage (`S7-05`):**
  - All 5 Trust Zones verified across `tests/security/`, Vitest + light/dark `axe-core`, and Playwright E2E security suites; pre-cutover third-party external pen-test scope ready.
- [x] **Final Release Audit & `develop -> main` Readiness (`S7-06`):**
  - `CHANGELOG.md`, `docs/SPRINT_BOARD.md`, `docs/ARCHITECTURE.md`, and `docs/API_CONTRACTS.md` synchronized and ready for `develop -> main` release promotion (`S7-07`).

---

## 3. Track 1–4 Readiness Sign-Off Table

| Gate | Track Owner | Verification Artifact / Command | Status |
| :--- | :---: | :--- | :---: |
| **Zone 4 Vault Crypto & Kill Switch** | Track 1 | `pytest tests/security/test_key_broker_*.py tests/security/test_admin_controls.py` | `Ready` |
| **GDPR Export & Account Crypto-Shred** | Track 1 / Track 2 | `pytest tests/security/test_gdpr_and_crypto_shred.py` | `Ready` |
| **`/.well-known/security.txt` & Runbook** | Track 1 | `pytest tests/security/test_security_txt_and_restore_drill.py` | `Ready` |
| **Neon PITR + R2 Restore Drill** | Track 1 | `python scripts/verify_restore_drill.py --mode offline` (plus staging `--mode live`) | `Ready` |
| **OpenAPI v1, Registry & Virtual Keys** | Track 2 | `python scripts/validate_registry.py` + `openapi_spec_validator` | `Ready` |
| **Telemetry, Canary & SSE Soak** | Track 2 / Track 4 | `pytest tests/gateway/ tests/load/test_sse_load_and_soak.py` | `Ready` |
| **Legal Pages, Cookie Banner, Privacy & Admin UI** | Track 3 | `cd web && npx vitest run && npm run test:e2e` | `Ready` |
| **Final Release Audit & `main` Promotion (`S7-06` / `S7-07`)** | Track 4 / All | All CI gates green -> `develop -> main` release PR | `Ready for Main Merge` |
