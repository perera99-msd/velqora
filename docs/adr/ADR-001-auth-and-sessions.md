# ADR-001: Authentication Provider, Sessions, MFA & Step-Up Re-Auth

- **Status:** `Superseded by` [ADR-001-auth-sessions](ADR-001-auth-sessions.md) (`Sprint 1 Part A` — FastAPI-native opaque sessions, Argon2id, `pyotp`, `py_webauthn`, Turnstile)
- **Track Owners:** Track 1 (Security & Vault) & Track 3 (Web Workspace)
- **Sprint Target:** Sprint 1 (`S1-01`)

---

## 1. Context

VELQORA is a Zero-Burn BYOK platform where users manage sensitive third-party API keys. Authentication must provide strong anti-abuse controls, MFA/passkeys, CSRF resilience, and step-up re-authentication before any key mutation—without incurring prohibitive per-MAU SaaS billing on a free user base.

---

## 2. Options Evaluated

| Criterion | Option A: Self-Hosted Better Auth / Auth.js (in Neon Postgres) | Option B: Managed Auth (Clerk / Auth0) |
| :--- | :--- | :--- |
| **Per-MAU Cost (Zero-Burn)** | `$0` incremental MAU fee; scales within existing Postgres | Free tiers cap MAUs (10K–25K) then charge steep per-MAU fees |
| **Cookie & CSRF Control** | Full control over `httpOnly`, `Secure`, `SameSite=Lax`, rotating session tokens | Partially abstracted behind vendor SDKs/domains |
| **Step-Up Re-Auth (`X-Reauth-Token`)** | Native short-lived re-auth assertion stored in Redis/Postgres | Custom token exchange / vendor-specific re-verification flows |
| **Passkeys (WebAuthn) & TOTP** | Supported via official plugins in Postgres schema | Built-in UI, often gated on higher paid tiers for advanced MFA |
| **Vendor Lock-In** | Zero; standard Postgres tables | High; migrating password hashes/sessions is complex |

---

## 3. Decision

Adopt **Option A (Self-Hosted Better Auth / Auth.js backed by Neon PostgreSQL + Redis session cache)** with the following mandatory security controls:

1. **Session Cookies:** Strictly `httpOnly`, `Secure`, `SameSite=Lax`, short-lived (`12h` sliding idle / `7d` absolute max), rotated on privilege elevation.
2. **CSRF Protection:** Synchronizer / double-submit `X-CSRF-Token` header verified on every state-changing `POST`/`PUT`/`PATCH`/`DELETE` request, paired with strict `Origin` / `Referer` validation.
3. **Bot & Credential-Stuffing Defense:** Cloudflare Turnstile required on signup, login, and password reset; per-user and per-IP Redis rate limits.
4. **MFA & Passkeys:** Native WebAuthn passkeys and TOTP MFA supported for all accounts.
5. **Mandatory Step-Up Re-Authentication:** Adding, replacing, or deleting/crypto-shredding keys (`POST /v1/keys`, `DELETE /v1/keys/*`) requires a fresh `X-Reauth-Token` (TTL `<= 5 minutes`) obtained via `POST /v1/auth/reauth` (password, passkey, or OTP). Every key mutation dispatches an email alert.

---

## 4. Consequences

- **Positive:** Eliminates per-MAU cost burn at public scale; keeps session revocation and step-up re-auth completely under Track 1 control.
- **Tradeoff:** Track 1 & Track 3 own auth UI screens, WebAuthn/TOTP edge cases, and security testing (covered in Sprint 1 & Sprint 7 Pen Test).
