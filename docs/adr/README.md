# Architecture Decision Records (ADRs)

| ID | Title | Track Owner | Status |
| :--- | :--- | :--- | :--- |
| [ADR-001](ADR-001-auth-and-sessions.md) | Authentication Provider, Sessions, MFA & Step-Up Re-Auth | Track 1 + Track 3 | `Superseded by ADR-001-auth-sessions` |
| [ADR-001-auth-sessions](ADR-001-auth-sessions.md) | Self-Hosted FastAPI-Native Zero-Trust Auth & Sessions | Track 1 + Track 2 | `Accepted — Sprint 1 Part A` |
| [ADR-002](ADR-002-code-execution-sandbox.md) | Ephemeral Code Execution Sandbox Runtime (gVisor vs. Firecracker) | Track 1 | `Proposed — Ready for Team Sign-Off` |
| [ADR-003](ADR-003-kms-and-envelope-encryption.md) | Cloud KMS Selection & Zero-Trust Envelope Encryption Spec | Track 1 | `Accepted (Superseded in Vendor Choice by ADR-003-kms-vendor)` |
| [ADR-003-kms-vendor](ADR-003-kms-vendor.md) | AWS KMS Root Key Selection & Local KMS Architecture | Track 1 | `Accepted — Sprint 1 Part B` |
| [ADR-004](ADR-004-vector-store-and-rls.md) | Vector Store (`pgvector`), Tenant Isolation & Postgres RLS Roles | Track 1 + Track 2 | `Accepted` |
| [ADR-004-auto-routing](ADR-004-auto-routing-and-failover.md) | Auto-Router, Redis Circuit Breakers & Mid-Stream Failover | Track 2 + Track 1 | `Accepted — Sprint 2 Part B` |
