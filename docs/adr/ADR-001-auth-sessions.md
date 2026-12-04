# ADR-001-auth-sessions: Self-Hosted FastAPI-Native Zero-Trust Auth & Sessions

- **Status:** `Accepted — Sprint 1 Part A`
- **Track Owners:** Track 1 (Security & Vault) & Track 2 (Gateway)
- **Supersedes:** [ADR-001: Auth Provider & Session/MFA/Passkey Architecture (Sprint 0 Proposal)](ADR-001-auth-and-sessions.md)

---

## 1. Decision Summary

VELQORA replaces the Sprint 0 Node/Better-Auth proposal with a **self-hosted, FastAPI-native zero-trust authentication system** inside `api/` (`app` schema in Neon PostgreSQL + Redis), ensuring:

1. **Zero MAU Cost & Single-Runtime Simplicity:** All authentication, session validation, CSRF checks, step-up re-auth, and key management execute inside the Python 3.12 FastAPI Gateway without external auth SaaS dependencies or cross-runtime token translation.
2. **Opaque Server-Side Sessions:** 256-bit cryptographically random session tokens (`secrets.token_urlsafe(32)`), stored strictly as **SHA-256 hashes** in `app.sessions` (`session_id_hash`). The browser receives `__Host-velqora_session` (`httpOnly`, `Secure`, `SameSite=Lax`, `Path=/`, no `Domain`). Idle timeout (`12h`) and absolute timeout (`7d`) are enforced server-side. Session IDs rotate on **login**, **MFA completion**, and **step-up re-auth** (session fixation defense).
3. **Password & MFA Hardening:**
   - **Argon2id** (`argon2-cffi`) password hashing with precomputed dummy verification to equalize timing on unknown-email logins and password-reset requests (zero account enumeration).
   - **TOTP** (`pyotp`) encrypted at rest inside `app.totp_secrets` using **AES-256-GCM** with an application-level encryption key (`AUTH_TOTP_ENCRYPTION_KEY`) and `AAD = velqora:totp:v1:{user_id}`.
   - **WebAuthn / Passkeys** (`py_webauthn` / `webauthn` v2) storing `credential_id`, `public_key`, and monotonic `sign_count` in `app.passkeys`.
4. **CSRF, Security Headers, Turnstile & Rate Limits:**
   - Signed double-submit CSRF token (`__Host-velqora_csrf` + `X-CSRF-Token`) + strict `Origin`/`Referer` allowlist on all state-changing routes (exempting only future token-authenticated `/v1/chat/completions` and `/v1/virtual/*` virtual gateway endpoints).
   - Strict CSP (`default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'` — zero `unsafe-inline`), HSTS, `X-Content-Type-Options: nosniff`, and `Referrer-Policy`.
   - Cloudflare Turnstile on signup, login, and password reset, strictly **fail-closed** (`mock` verifier permitted exclusively when `APP_ENV` is `local` or `test`).
   - Redis sliding-window rate limits per IP and per account plus progressive exponential lockout.
5. **Step-Up Re-Auth & Key Broker Integration:**
   - `POST /v1/auth/reauth` verifies password, passkey assertion, or TOTP and issues a session-bound 5-minute grant (`app.reauth_grants`), enforced by `require_recent_reauth` on `POST /v1/keys`, `PUT /v1/keys/{key_id}`, `DELETE /v1/keys/{key_id}`, and `DELETE /v1/keys` (crypto-shred requiring typed confirmation).
   - `BrokerClient` signs short-lived (`<= 60s`) Ed25519 tokens (`aud=key-broker`, `sub=api`, `scope`, `jti`) using `SERVICE_AUTH_PRIVATE_KEY` from env. `api/` (`web_role`) reads ONLY `vault.key_metadata` (`SELECT`) and never touches `vault.vault_keys` or `vault.user_deks`.
6. **Security Email Alerts:** Pluggable `EmailProvider` (`console` / `mailpit` in local dev) dispatching zero-secret alerts on every key mutation, new-session login, MFA change, and password change.
