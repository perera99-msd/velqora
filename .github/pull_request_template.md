## Summary

<!-- Describe what this PR changes and link the Sprint Board ticket ID. -->

- **Sprint:** Sprint 0 / 1 / 2 / 3 / 4 / 5 / 6 / 7
- **Engineering Track:** Track 1 / Track 2 / Track 3 / Track 4
- **Ticket ID:** `S0-XX`

## Verification Checklist

- [ ] **Conventional Commit & Signing:** Commits follow Conventional Commits and are cryptographically signed (`git commit -S`).
- [ ] **OpenAPI Contract Sync:** `docs/openapi/v1.yaml` and `docs/API_CONTRACTS.md` updated before or alongside any API changes.
- [ ] **Database Migrations:** Any schema change uses Alembic (`api/alembic/versions/`) with a verified `downgrade()` rollback.
- [ ] **Zero-Trust & Redaction:** No plaintext keys, no "Reveal Key" paths, no Redis key caching, and secret-redaction checks pass (`gsk_`, `sk-`, `AIza`, `nvapi-`, `thsk-`, `vq_`, `Bearer`).
- [ ] **Tenant & Sandbox Isolation:** Any `pgvector` query enforces parameterized `user_id` + RLS; file/sandbox paths respect Zone 2 / Zone 5 boundaries.
- [ ] **UI & Accessibility (Track 3):** Mobile-first layout, Light/Dark contrast, WCAG 2.1 AA keyboard/ARIA checks, and Empty/Loading/Error states verified.
- [ ] **Documentation & Board:** `docs/SPRINT_BOARD.md`, `CHANGELOG.md`, and affected living docs updated.
