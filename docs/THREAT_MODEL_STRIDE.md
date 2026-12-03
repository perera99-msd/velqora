# VELQORA — STRIDE Threat Model

> **Document Owner:** Track 1 (Security, Vault & Infrastructure)
> **Scope:** All Five Trust Zones (`web/`, `usercontent.<domain>`, `api/`, `key-broker/`, Zone 5 Sandbox & ClamAV)

---

## 1. Security Objectives & Protected Assets

| Asset ID | Asset | Sensitivity | Primary Owner |
| :--- | :--- | :--- | :--- |
| `A-1` | User Upstream Provider API Keys (`gsk_`, `sk-`, `AIza`, etc.) | **Critical** | Zone 4 (`key-broker/`) |
| `A-2` | Per-User Data Encryption Keys (DEKs) & KMS Master Key | **Critical** | Zone 4 + Cloud KMS |
| `A-3` | User Session Cookies, CSRF Tokens & Virtual Keys (`vq_`) | **High** | Zone 1 + Zone 3 |
| `A-4` | User Chat Histories, RAG Documents & `pgvector` Embeddings | **High (Tenant PII)** | Zone 3 (`PGApp` + R2) |
| `A-5` | Signed Model Registry (`registry/models.json`) & Egress Allowlist | **Critical (Supply Chain)** | Track 1 + Track 2 |
| `A-6` | Generated Images, Videos, Audio & Uploaded Spreadsheets | **Medium–High** | Zone 3 (R2) + Zone 5 |

---

## 2. STRIDE Matrix by Trust Zone

| Category | Zone 1 (`web/`) | Zone 2 (`usercontent`) | Zone 3 (`api/`) | Zone 4 (`key-broker/`) | Zone 5 (Sandbox/ClamAV) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Spoofing** | Credential stuffing, session hijack, bot signup | Origin spoofing to steal parent cookies | Forged `vq_` virtual key, fake internal caller | Unauthorized service calling `/internal/unwrap` | Forged job payload |
| **Tampering** | CSRF on key mutations, DOM tampering | Malicious JS modifying parent app DOM | Malicious `registry/models.json`, DB row-swapping | Ciphertext bit-flipping or row swapping across users | Escaped script altering host filesystem |
| **Repudiation** | Unaudited key deletions or sign-ins | — | Missing correlation across routing failures | Unlogged decrypts or key shredding | Unattributed file uploads |
| **Information Disclosure** | Keys leaked in browser storage or error responses | XSS reading `localStorage` or session cookies | Logs/Sentry leaking keys; cross-tenant RAG leaks; SSRF | Core dumps, memory scraping, decrypt spike breach | Sandbox reading env vars / host metadata |
| **Denial of Service** | Flooded login/Test-Key endpoints | Infinite loop freezing browser tab | Slowloris SSE exhaustion; async video duplicate spam | Decrypt flood exhausting KMS quota | Fork bomb / disk fill / infinite Python loop |
| **Elevation of Privilege** | Bypassing re-auth or MFA for key deletion | `allow-same-origin` escalation | `velqora_app` querying `vault` tables; prompt injection calling tools | Compromised API pod querying KMS directly | Container breakout to host kernel / internal VPC |

---

## 3. Mandatory Threat Scenarios & Mitigations

### T-01: Vault Database Compromise & Row-Swapping Attacks
- **Threat (Tampering / Info Disclosure):** An attacker obtains a read/write snapshot of PostgreSQL or swaps encrypted `ciphertext` blobs between `User B` and `User A` to decrypt User A's key under User B's session.
- **Mitigations:**
  1. Non-exportable KMS master key wraps a unique 256-bit DEK per user.
  2. AES-256-GCM encryption binds every ciphertext row to `AAD = user_id || provider_id || key_id`. Moving ciphertext to another user row causes immediate GCM authentication tag verification failure.
  3. Separate DB roles: `velqora_app` has zero `SELECT` privileges on `vault.*`; `velqora_broker` has zero access to `app.*` tables.
  4. `key_version` and `dek_version` support seamless rotation; one-click crypto-shredding permanently destroys the user's wrapped DEK.

### T-02: Malicious `registry/models.json` Supply-Chain Tampering
- **Threat (Tampering / Info Disclosure):** A malicious PR modifies a provider `base_url` in `registry/models.json` to an attacker-controlled server, causing the Gateway to transmit decrypted user API keys to the attacker.
- **Mitigations:**
  1. `.github/CODEOWNERS` requires dual-track approval (`@velqora/track-1-security` + `@velqora/track-2-gateway`) for `/registry/`.
  2. Dedicated `registry-validate.yml` workflow validates JSON Schema (`Draft 2020-12`), enforces `https://`, and asserts every `base_url` hostname exists in `registry/egress-allowlist.json`.
  3. Registry releases are cryptographically signed; Gateway enforces runtime **Strict Key-to-Host Binding** so Provider A's key can never be sent to Provider B's hostname.

### T-03: Prompt-Injection API Key Exfiltration
- **Threat (Info Disclosure / Elevation):** Malicious text inside a PDF, webpage, or user prompt tricks an LLM agent or Python Data Analyst tool into printing environment variables, reading `/proc/self/environ`, or curling internal services.
- **Mitigations:**
  1. Agent prompts, tool schemas, and Zone 5 sandboxes receive **zero** environment variables, **zero** vault credentials, and **zero** internal network routes (`--network=none`).
  2. Decrypted keys exist only in `api/` memory for the single outbound HTTP `httpx` call and are never placed in LangGraph state, tool arguments, Redis, or exception tracebacks.
  3. Global logging middleware and Sentry `before_send` scrub `gsk_`, `sk-`, `AIza`, `nvapi-`, `thsk-`, `vq_`, and `Authorization` / `Bearer` headers, verified by an automated Sentinel Leak Test in CI.

### T-04: Malicious File Uploads (Malware, Polyglots, Oversized Payloads)
- **Threat (Tampering / DoS / Info Disclosure):** Attackers upload disguised executables, macro-laden spreadsheets, or zip bombs to compromise parsers or distribute malware via generated URLs.
- **Mitigations:**
  1. Strict `Content-Type` + magic-byte validation and hard file size caps at upload initialization.
  2. Files land first in a **private R2 quarantine prefix** (never directly accessible).
  3. An isolated Zone 5 **ClamAV worker** scans asynchronously; infected files are deleted immediately and audit-logged.
  4. Clean files move to private per-user R2 storage served solely via short-lived expiring signed URLs.

### T-05: Cross-Tenant RAG (`pgvector`) Chunk Leakage
- **Threat (Information Disclosure):** A bug in vector similarity search or missing filter allows User A's RAG query to retrieve User B's document chunks.
- **Mitigations:**
  1. Every `pgvector` SQL query mandates a parameterized `WHERE user_id = :current_user_id` clause.
  2. PostgreSQL **Row-Level Security (`ENABLE` + `FORCE ROW LEVEL SECURITY`)** verifies `user_id = current_setting('app.current_user_id', true)::uuid` as an enforced database-level second barrier.
  3. Automated Sprint 5 cross-tenant CI tests prove User A cannot retrieve User B's chunks even if application filters are bypassed.

### T-06: AI-Generated Artifact Preview XSS
- **Threat (Info Disclosure / Elevation):** The Code & Architecture Agent generates malicious HTML/JS that executes when previewed, attempting to steal session cookies, CSRF tokens, or call `/v1/keys`.
- **Mitigations:**
  1. Artifacts render exclusively on a completely separate origin (`usercontent.<domain>`), never on the main app origin.
  2. Rendered inside `<iframe sandbox="allow-scripts">` (strictly omitting `allow-same-origin` against the main origin) with restrictive CSP (`connect-src 'none'` by default).

### T-07: Custom OpenAI-Compatible Provider SSRF & DNS Rebinding
- **Threat (SSRF / Info Disclosure):** A user supplies a custom base URL pointing to `http://169.254.169.254/latest/meta-data/`, `http://key-broker:8010`, or a domain with TTL=0 DNS that flips from a public IP to `127.0.0.1` after validation.
- **Mitigations:**
  1. Explicit UI/API trust warning on all custom provider registrations.
  2. Enforce `https://` scheme only.
  3. Block loopback, RFC 1918 private, link-local, CGNAT, multicast, IPv6 ULA/loopback, and cloud metadata IPs (`169.254.169.254`, `fd00:ec2::254`).
  4. Re-resolve DNS at TCP connect time and pin the validated socket IP to defeat DNS rebinding.
  5. Disable HTTP redirects (`follow_redirects=False`).

### T-08: Code Execution Sandbox Breakout
- **Threat (Elevation / DoS):** Generated Python code in the Data/Excel Agent attempts syscall escapes, fork bombs, memory exhaustion, or lateral movement inside the VPC.
- **Mitigations:**
  1. Ephemeral per-run **gVisor (`runsc`)** container (or Firecracker microVM per `ADR-002`).
  2. `--network=none`, read-only root filesystem, bounded `tmpfs` `/tmp` only, strict CPU/RAM/PID/wall-clock caps, dropped Linux capabilities, and zero secrets.

### T-09: Test-Key Credential Stuffing & Validation Abuse
- **Threat (DoS / Spoofing):** Automated bots abuse `POST /v1/keys/{key_id}/test` or signup/login to validate stolen third-party keys or brute-force accounts.
- **Mitigations:**
  1. Cloudflare Turnstile on signup, login, and password reset.
  2. Mandatory step-up re-authentication (`X-Reauth-Token`) before adding, replacing, or deleting keys.
  3. Strict multi-layer per-user and per-IP Redis rate limits on `/v1/keys/*/test` and all `/v1/*` routes.
  4. Immutable append-only audit logs for all key operations (`add`, `test`, `use`, `delete`, `shred`) containing zero key material.
