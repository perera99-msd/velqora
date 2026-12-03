# VELQORA Signed Model Registry & Feature Flags

> **Owners:** Track 1 (Security) & Track 2 (Gateway) — changes to `registry/` require dual-track `CODEOWNERS` approval and pass `.github/workflows/registry-validate.yml`.

## Files

- `schema/models.schema.json`: JSON Schema (Draft 2020-12) governing `models.json`.
- `schema/egress-allowlist.schema.json`: JSON Schema (Draft 2020-12) governing `egress-allowlist.json`.
- `models.json`: Verified late-2026 provider & model catalog across Tiers 1–4 + Zero-Key Overflow Pool (excludes retired/paywalled services).
- `egress-allowlist.json`: Explicit HTTPS hostnames permitted for registry outbound calls, plus explicitly blocked retired providers.
- `feature-flags.json`: Granular toggles for all 8 specialized agents, platform capabilities, and per-provider instant kill-switches.

## Local Validation

```bash
make validate-registry
```
