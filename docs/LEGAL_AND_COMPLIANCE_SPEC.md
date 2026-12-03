# VELQORA — Legal, Privacy, Compliance & Content Safety Spec

> **Document Owner:** Track 1 (Security) + Track 3 (Web) + Track 4 (Docs/Compliance)
> **Launch Gate:** Mandatory completion in Sprint 7 before Phase 2 Public Free BYOK Launch.

---

## 1. Launch Legal Pack

1. **Privacy Policy:**
   - Explains data minimization: chat threads, `pgvector` embeddings, encrypted BYOK vault rows, and private R2 uploads.
   - Documents Zero-Trust key handling (write-only storage, ephemeral single-call decryption, zero sale/sharing of keys).
   - Explicitly states **Privacy Shield** behavior and distinguishes Zero-Training upstream providers (Groq, Cloudflare, Z.ai, Paid) from training-enabled free endpoints (Google AI Studio outside EEA/UK/CH).
   - Discloses cookieless/IP-anonymized onboarding funnel analytics (Plausible/PostHog self-hosted, zero PII/key payloads).
2. **Terms of Service (BYOK Liability & Upstream Terms):**
   - Clarifies that users operate third-party models under their own upstream provider accounts and API keys.
   - Requires users to abide by upstream restrictions surfaced via persistent UI badges (e.g., Cohere Trial *Non-Commercial Only*, NVIDIA NIM *Prototyping / Non-Production Only*, Alibaba/BytePlus *Free Quota Only*).
   - Disclaims platform liability for upstream provider rate limits, model outputs, deprecations, or third-party billing overages if a user enables paid escalation or fails to enable upstream free-quota caps.
3. **Cookie Consent Banner:**
   - Strictly necessary session/CSRF/Turnstile cookies documented transparently; optional analytics require explicit consent where applicable, defaulting to cookieless anonymized telemetry.

---

## 2. GDPR Data Subject Rights (Self-Service)

| Capability | Endpoint / Mechanism | Requirement |
| :--- | :--- | :--- |
| **Data Export** | Self-service GDPR Export (`JSON` / `ZIP`) | Exports user profile metadata, threads, messages, uploaded document metadata, and masked key fingerprints (NEVER plaintext keys). |
| **Crypto-Shredding Keys** | `DELETE /v1/keys/shred-all` | Permanently destroys user's wrapped DEK and all encrypted key rows so even backups cannot decrypt keys. |
| **Full Account Deletion** | Account Deletion flow (requires re-auth) | Crypto-shreds DEK + keys, deletes R2 user objects, cascades `app` tables + `pgvector` embeddings, and records redacted deletion receipt. |

---

## 3. Multimodal Content Safety & Abuse Controls

- **In-App Report / Flag Content:** Both **Image Studio** and **Video Studio** expose a persistent **Report / Flag Content** action on generated assets.
- **Moderation Review Queue & Rapid R2 Takedown:** Flagged assets enter an internal moderation queue with one-click R2 asset deletion and hash blocklisting.
- **Platform Abuse Handling:** Multi-layer per-user and per-IP Redis rate limits, Cloudflare Turnstile on auth flows, automated abuse heuristics, and Admin Account Suspension / Key-Broker Kill Switch.

---

## 4. Responsible Disclosure (`/.well-known/security.txt`)

- Hosted at `web/public/.well-known/security.txt` conforming to **RFC 9116** (`Contact`, `Expires`, `Preferred-Languages`, `Canonical`, `Policy`), paired with root `SECURITY.md`.
