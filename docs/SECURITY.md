# VELQORA — Responsible Disclosure & Security Policy

> **Document Owner:** Track 1 (Security, Vault & Infrastructure)
> **Canonical Metadata:** `https://velqora.dev/.well-known/security.txt` (also served by Gateway `GET /.well-known/security.txt`)

---

## 1. Zero-Trust Architecture Overview

VELQORA (*"One Universe. Infinite Intelligence."*) is a Zero-Burn Bring-Your-Own-Key (BYOK) AI Gateway & Multi-Agent Workspace built across **Five Isolated Trust Zones**:

1. **Zone 1 — Public Web & Edge (`web/`):** Next.js 15 App Router enforcing per-request nonce CSP, WAF/Turnstile, double-submit CSRF, and `httpOnly`/`Secure`/`SameSite=Lax` cookies.
2. **Zone 2 — Untrusted Artifact Origin (`usercontent.<domain>`):** Separate origin rendering AI-generated HTML/React/Mermaid previews in `<iframe sandbox="allow-scripts">` with zero `allow-same-origin` privilege.
3. **Zone 3 — Core Application & Gateway (`api/`):** FastAPI gateway enforcing SSRF/Egress guardrails, Auto Mode routing, tenant isolation (`WHERE user_id = :uid` + PostgreSQL `FORCE ROW LEVEL SECURITY`), and step-up re-authentication. Never holds KMS IAM permissions.
4. **Zone 4 — Isolated Key Broker (`key-broker/`):** Zero public ingress; exclusive holder of Cloud KMS IAM access, per-user AES-256-GCM DEK envelope encryption (`AAD = user_id || provider_id || key_id`), `RLIMIT_CORE=0`, and immutable key audit logs.
5. **Zone 5 — Untrusted Execution & Scanning:** Air-gapped gVisor (`runsc`) / Firecracker Python sandbox (`--network=none`) and isolated ClamAV quarantine scanning worker.

---

## 2. Reporting Channels

**Please do NOT open public GitHub Issues, Discussions, or Pull Requests for security vulnerabilities.**

Submit private vulnerability reports through either channel:

1. **Email:** [`security@velqora.dev`](mailto:security@velqora.dev) (listed in `/.well-known/security.txt`).
2. **GitHub Security Advisories:** Private submission via **Security -> Advisories -> Report a vulnerability** on `perera99-msd/velqora`.

### Recommended Report Contents

- Affected component or Trust Zone (`web/`, `usercontent.<domain>`, `api/`, `key-broker/`, `registry/`, `infra/`).
- Vulnerability class (e.g., key vault disclosure, cross-tenant RLS/RAG bypass, SSRF/DNS rebinding, Zone 2 artifact escape, sandbox escape, authentication/CSRF bypass).
- Minimal reproducible steps or proof-of-concept using **synthetic/test-only accounts and keys**.
- Assessment of security impact and any observed logs or request IDs (`X-Request-ID`).

---

## 3. Safe Harbor for Good-Faith Security Researchers

Track 1 authorizes good-faith security research conducted in strict compliance with this policy. We will not initiate legal action or refer a researcher to law enforcement for accidental, good-faith violations if you:

- Limit testing strictly to **accounts, sessions, and synthetic API keys owned by you**.
- Make every effort to avoid privacy violations, data destruction, cross-tenant data access, or service degradation.
- Stop testing immediately and report to `security@velqora.dev` if you accidentally encounter non-public data or another tenant's records, and purge any local copies upon resolution.
- Do not exploit a vulnerability beyond the minimal proof required to demonstrate its existence.
- Allow VELQORA reasonable coordinated remediation time prior to public disclosure.

---

## 4. Coordinated Disclosure & Response SLAs

| Milestone | Target SLA |
| :--- | :--- |
| **Initial Report Acknowledgement** | Within **24 hours** |
| **Triage & Severity Classification (`SEV-1`–`SEV-3`)** | Within **72 hours** |
| **`SEV-1` Critical Remediation** | Within **7 days** (immediate mitigation via Kill Switch / runbook) |
| **`SEV-2` High Remediation** | Within **14 days** |
| **`SEV-3` Medium / Low Remediation** | Within **30 days** |
| **Coordinated Public Disclosure Window** | Default **90 days** from triage (or earlier upon mutual agreement after patch verification) |

---

## 5. Scope & Out-of-Scope Rules

### In Scope

- First-party VELQORA web origin (`web/`), isolated artifact origin (`usercontent.<domain>`), Core Gateway (`api/`), Isolated Key Broker (`key-broker/`), and Zone 5 sandbox/quarantine pipelines.
- Authentication, TOTP MFA, WebAuthn passkeys, step-up re-authentication, virtual developer keys (`uah_...`), PostgreSQL RLS isolation, private R2 signed URLs, and cryptographic envelope verification.

### Strictly Out of Scope

- **Third-Party Upstream AI Providers & Other Users' Quotas:** Researchers MUST **never** test vulnerabilities against third-party upstream AI providers (Google AI Studio, Groq, OpenRouter, Cloudflare, Anthropic, OpenAI, etc.) using other users' keys, pooled keys, or unauthorized provider quotas.
- Volumetric Denial-of-Service (DoS/DDoS), credential stuffing, or uncoordinated automated scanner traffic against production/staging infrastructure without prior written authorization from Track 1.
- Upstream provider model safety outputs, rate limits, or third-party account billing issues.
- Social engineering, phishing, or physical attacks against contributors or infrastructure providers.
- Findings missing a concrete security impact (e.g., missing best-practice headers without exploitability, self-XSS requiring user paste in DevTools, or already-documented non-sensitive public status fields on `GET /v1/status`).
