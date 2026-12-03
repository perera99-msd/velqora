# VELQORA Automated Test Suites (`tests/`)

> **Track Owner:** Track 4 (Quality, Testing & Documentation)

See [`docs/TESTING_STRATEGY.md`](../docs/TESTING_STRATEGY.md) for the full test pyramid.

- `unit/`: Auto Mode 4-stage scorer, Privacy Shield filter, Redis Circuit Breaker, Compatibility Guard, SSRF validator (Sprint 1–2).
- `contract/`: OpenAPI 3.1 contract verification & deterministic `mock-server/` failure matrix tests.
- `security/`: Sentinel Secret-Leak error-path tests, Cross-Tenant `pgvector` RLS isolation tests, AAD row-swapping tests.
- `e2e/`: Playwright end-to-end flows + `@axe-core/playwright` WCAG 2.1 AA checks (Sprint 3–6).
