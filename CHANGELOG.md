# Changelog

All notable changes to **VELQORA** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased] - Sprint 0

### Added
- **Engineering Constitution & Context:** Added `.antigravityrules` enforcing the 5 trust zones, Zero-Trust Key Vault invariants, SSRF guardrails, `pgvector` + RLS tenant isolation, separate-origin artifact sandboxing, WCAG 2.1 AA standards, and Git/OpenAPI hygiene; added `PROJECT_CONTEXT.md`.
- **Repository Governance & CI/Security:** Added `README.md`, `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `Makefile`, `.gitignore`, `.editorconfig`, `.pre-commit-config.yaml`, `.gitleaks.toml`, `.github/CODEOWNERS`, `.github/dependabot.yml`, PR/Issue templates, and GitHub Actions workflows (`ci.yml`, `security-scan.yml`, `registry-validate.yml`).
- **Living Documentation & ADRs:** Archived authoritative reference PDF to `docs/reference/VELQORA-Master-Architecture-and-Sprint-Roadmap.pdf`; created `ARCHITECTURE.md`, `THREAT_MODEL_STRIDE.md`, `API_CONTRACTS.md`, `AGENTS_SPEC.md`, `MODEL_REGISTRY.md`, `PROVIDER_GUIDES.md`, `SECURITY_BREACH_RUNBOOK.md`, `LEGAL_AND_COMPLIANCE_SPEC.md`, `TESTING_STRATEGY.md`, `SPRINT_BOARD.md`, and ADRs 001–004.
- **Signed Model Registry & Feature Flags:** Added Draft 2020-12 JSON Schemas (`registry/schema/`), verified late-2026 provider catalog (`registry/models.json`), explicit HTTPS egress allowlist (`registry/egress-allowlist.json`), and per-agent/provider flags (`registry/feature-flags.json`).
- **OpenAPI v1 & Service Skeletons:** Added `docs/openapi/v1.yaml` (OpenAPI 3.1.0), runnable FastAPI skeletons for `api/` and isolated `key-broker/`, deterministic `mock-server/` simulating provider failures (`429`, `401`, `503`, slow TTFT, mid-stream error, malformed JSON), Next.js 15 `web/` skeleton with `security.txt`, and `infra/docker-compose.local.yml` with PostgreSQL `pgvector` least-privilege roles.
