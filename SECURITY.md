# Security Policy

## Supported Versions

| Version / Stage | Supported | Notes |
| :--- | :--- | :--- |
| `0.1.x-alpha` (Sprints 0–6) | Internal Only | Pre-launch staging / Phase 1 internal dogfooding builds |
| `1.0.x` (Phase 2 Launch) | Active Security Support | Public Free BYOK release after third-party penetration test |

---

## Zero-Trust Security Commitments

VELQORA is architected around five isolated trust zones so no single layer compromise exposes user API keys or cross-tenant data:

- **Non-Exportable KMS Master Keys & Per-User DEKs:** AES-256-GCM envelope encryption bound with `AAD = user_id || provider_id || key_id` inside an isolated `key-broker/` service with no public ingress.
- **Ephemeral In-Memory Plaintext Only:** Decrypted keys exist strictly for a single outbound HTTP call and are never cached in Redis, written to disk, logged, or returned via any API endpoint.
- **Tenant & Execution Isolation:** Mandatory parameterized `user_id` filters + PostgreSQL Row-Level Security (RLS) for RAG vectors; separate-origin `usercontent.<domain>` sandboxed iframes for artifacts; air-gapped gVisor/Firecracker execution (`--network=none`) and ClamAV scanning for uploaded files.

---

## Reporting a Vulnerability

**Please do NOT open public GitHub Issues for security vulnerabilities.**

1. **Preferred Channel:** Submit a private report via GitHub **Security -> Advisories -> Report a vulnerability** on this repository, email `security@velqora.dev`, or consult `/.well-known/security.txt` ([`web/public/.well-known/security.txt`](web/public/.well-known/security.txt)).
2. **Full Responsible Disclosure Policy & Safe Harbor:** See [`docs/SECURITY.md`](docs/SECURITY.md).
3. **Include in Your Report:**
   - Affected component/trust zone (`web/`, `api/`, `key-broker/`, `registry/`, `infra/`).
   - Step-by-step reproduction or proof-of-concept using synthetic/non-production data only.
   - Potential security impact (e.g., key exposure, cross-tenant RAG leak, SSRF, XSS, sandbox escape).

### Coordinated Disclosure SLA

- **Acknowledgement:** Within 24 hours.
- **Initial Triage & Severity Classification:** Within 72 hours.
- **Critical (`SEV-1`) Remediation Target:** Within 7 days, following [`docs/SECURITY_BREACH_RUNBOOK.md`](docs/SECURITY_BREACH_RUNBOOK.md).

### Out of Scope

- Third-party upstream provider outages or upstream model content moderation policies (report upstream issues to the respective provider).
- Automated vulnerability scanners generating volumetric traffic against staging/production endpoints without prior written authorization.
