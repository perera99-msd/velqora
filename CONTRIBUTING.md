# Contributing to VELQORA

Welcome to **VELQORA — One Universe. Infinite Intelligence.**
Every contributor must follow the architectural and security invariants in [`.antigravityrules`](.antigravityrules).

---

## Engineering Tracks (Team-Scalable Ownership)

Responsibilities are organized into four modular Engineering Tracks rather than tied to specific individuals:

- **Track 1 — Security, Vault & Infrastructure:** `key-broker/`, `infra/`, `.gitleaks.toml`, `SECURITY.md`, `docs/adr/`, `docs/THREAT_MODEL_STRIDE.md`, `docs/SECURITY_BREACH_RUNBOOK.md`
- **Track 2 — Gateway, Routing & Agents:** `api/`, `registry/`, `mock-server/`, `docs/openapi/`
- **Track 3 — Web Workspace, Studios & Onboarding:** `web/`
- **Track 4 — Quality, Testing & Documentation:** `tests/`, `docs/`

---

## Git Flow & Branching Rules

- **`main`:** Protected production branch. Receives merges exclusively from `develop` via PR with green CI, security scans, and peer review.
- **`develop`:** Active integration branch (staging target). Direct commits and direct pushes are prohibited.
- **Short-Lived Feature Branches (branch from `develop`):**
  - `feat/<ticket>-<slug>` (e.g., `feat/S1-02-key-broker-envelope`)
  - `fix/<ticket>-<slug>`
  - `sec/<ticket>-<slug>`
  - `docs/<slug>`

### Signed & Conventional Commits

All commits MUST follow [Conventional Commits](https://www.conventionalcommits.org/) and SHOULD be cryptographically signed (`git commit -S`):

- Types: `feat`, `fix`, `sec`, `docs`, `chore`, `refactor`, `test`, `ci`, `build`
- Scopes: `repo`, `architecture`, `registry`, `openapi`, `api`, `key-broker`, `mock-server`, `web`, `infra`, `tests`, `ci`

---

## Development & Verification Gate

1. **Contract-First APIs:** Update `docs/openapi/v1.yaml` before modifying FastAPI routes or Next.js API clients.
2. **Database Migrations:** All PostgreSQL schema changes require an Alembic migration in `api/alembic/versions/` with a tested `downgrade()`.
3. **Zero Secrets:** Never commit real keys, tokens, or `.env` files. Use `CHANGE_ME_LOCAL_ONLY` in examples.
4. **Pre-PR Verification:**
   ```bash
   make validate-registry
   make lint
   make secret-scan
   make test
   ```
5. **Documentation Sync:** Update `docs/SPRINT_BOARD.md`, `CHANGELOG.md`, and affected living docs under `docs/` before requesting review.
