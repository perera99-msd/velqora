# VELQORA — Testing & Verification Strategy

> **Document Owner:** Track 4 (Quality, Testing & Documentation)
> **Test Suites:** `tests/unit/`, `tests/contract/`, `tests/security/`, `tests/e2e/`, `infra/k6/`

---

## 1. Test Pyramid & Coverage Gates

| Layer | Directory / Tool | What It Verifies | Gate |
| :--- | :--- | :--- | :--- |
| **Unit Tests** | `tests/unit/` (`pytest`) | Auto Mode 4-stage scorer weights, Privacy Shield exclusions, Redis Circuit Breaker state machine, Strict Compatibility Guard, SSRF IP/DNS validator, Key-to-Host binding | Every PR |
| **Contract Tests** | `tests/contract/` (`pytest` + OpenAPI 3.1 + `mock-server/`) | `api/` request/response/SSE schema compliance against `docs/openapi/v1.yaml` and deterministic `mock-server/` error modes | Every PR |
| **Security Tests** | `tests/security/` (`pytest` + `gitleaks` + Trivy) | Sentinel Secret-Leak test, Cross-Tenant `pgvector` RLS isolation test, SSRF/DNS-rebinding tests, AAD row-swapping rejection | Every PR |
| **E2E & Accessibility** | `tests/e2e/` (Playwright + `@axe-core/playwright`) | Onboarding wizard, Chat streaming, Mid-stream recovery, Studio flows, Light/Dark themes, WCAG 2.1 AA keyboard & ARIA checks | Staging / Pre-release |
| **Load & Soak Tests** | `infra/k6/` (`k6`) | Concurrent long-lived SSE streams, slow clients, abrupt disconnects, memory stability, worker saturation | Phase 2 Launch Gate |

---

## 2. Mandatory Automated Security Tests

### A. Sentinel Secret-Leak Error-Path Test
- Injects a synthetic sentinel key matching every scrubbed prefix (`gsk_`, `sk-`, `AIza`, `nvapi-`, `thsk-`, `vq_`) through **every** Gateway failure path:
  - `HTTP 401`, `HTTP 429` (RPM & RPD), `HTTP 503`, connect timeout, slow TTFT timeout, mid-stream error chunk, and malformed JSON.
- Captures all FastAPI structured logs, exception tracebacks, and mock Sentry `before_send` payloads.
- **Assertion:** Zero occurrences of the sentinel key or `Authorization: Bearer ...` values anywhere in emitted logs, tracebacks, or HTTP error responses.

### B. Cross-Tenant RAG (`pgvector` + RLS) Isolation Test
- Seeds `pgvector` document chunks for **User A** and **User B**.
- Executes queries as **User A** (`app.current_user_id = user_a`) including deliberate attempts without explicit `WHERE user_id` clauses (simulating an application bug).
- **Assertion:** PostgreSQL Row-Level Security (`FORCE ROW LEVEL SECURITY`) guarantees User A retrieves **zero** chunks belonging to User B.

---

## 3. Mock Provider Failure Matrix (`mock-server/`)

Track 2 and Track 4 test against `mock-server/app/main.py` using `model` names or `X-Mock-Scenario` headers:

| Scenario ID | Simulated Behavior | Expected Gateway / UI Outcome |
| :--- | :--- | :--- |
| `mock-ok` | Normal JSON or multi-chunk SSE + `[DONE]` | `200 OK` + `route_meta` pill + `done` event |
| `mock-429-rpm` | `429` + `Retry-After: 60` | Redis `COOLING_DOWN` (60s) -> transparent pre-stream failover |
| `mock-429-rpd` | `429` + `Retry-After: 86400` | Redis `EXHAUSTED` until UTC/PT reset -> failover |
| `mock-401` | `401 invalid_api_key` | Key marked `INVALID`, zero retry loop, Settings warning badge |
| `mock-503` | `503` + `Retry-After: 15` | Pre-stream failover to Candidate #2 |
| `mock-slow-ttft` | Sleeps `X-Mock-Delay-Ms` (default 2500ms) | Triggers Gateway TTFT timeout when configured below delay -> failover |
| `mock-midstream-error` | Streams 3 SSE token chunks, emits error & drops | Partial message saved (`status="interrupted"`) + recovery banner |
| `mock-malformed-json` | `200 OK` broken JSON / malformed SSE | Caught safely, secret-scrubbed, triggers failover or clean recovery |
