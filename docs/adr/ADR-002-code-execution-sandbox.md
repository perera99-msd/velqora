# ADR-002: Ephemeral Code Execution Sandbox Runtime (gVisor vs. Firecracker)

- **Status:** `Proposed — Ready for Team Sign-Off`
- **Track Owner:** Track 1 (Security & Infrastructure)
- **Sprint Target:** Sprint 5 (`S5-01`)

---

## 1. Context

Agent #5 (**Data & Excel Analyst Agent**) executes LLM-generated Python/Pandas scripts over user-uploaded `.csv` and `.xlsx` datasets to compute statistics, generate charts, and produce cleaned spreadsheets. Because LLM-generated code is untrusted (and vulnerable to prompt injection inside uploaded spreadsheets), execution must be strictly isolated in **Trust Zone 5**.

---

## 2. Options Evaluated

| Criterion | Option A: Ephemeral `gVisor (runsc)` Containers | Option B: Self-Hosted Firecracker microVMs | Option C: Managed microVM / Sandbox API |
| :--- | :--- | :--- | :--- |
| **Isolation Boundary** | User-space Go kernel intercepting Linux syscalls | Hardware KVM virtualization (separate guest kernel) | Hardware KVM managed externally |
| **Host Requirements** | Standard Linux nodes / Kubernetes / Cloud Run-style OCI | Requires bare-metal or nested KVM (`dev/kvm`) | External SaaS account |
| **Ops & Staffing Overhead** | Low; integrates directly with standard OCI/Docker tooling | High; requires custom VM rootfs, snapshot, and KVM fleet ops | Low ops, but introduces third-party cost/latency |
| **Zero-Network & Caps** | `--network=none`, `--read-only`, `--tmpfs /tmp:size=64m` | Virtio-net omitted, read-only root block, cgroups | Depends on vendor SLA |

---

## 3. Decision

Recommend **Option A: Ephemeral per-run `gVisor (runsc)` containers** for Phase 1 and early Phase 2 behind a clean `SandboxRunner` interface so Track 1 can swap in **Firecracker microVMs** on KVM-capable hosts later without altering Agent #5 code:

1. **Ephemeral Lifecycle:** One fresh container per execution; destroyed immediately after output extraction.
2. **Zero Network & Zero Secrets:** `--network=none`, zero environment secrets, zero vault/internal VPC routes.
3. **Read-Only Root & Bounded `/tmp`:** Read-only root filesystem with bounded `tmpfs` `/tmp` (`64 MB`) for output charts/cleaned `.xlsx`.
4. **Hard Resource Caps:** `0.5–1.0 vCPU`, `512 MB` RAM, `64` PIDs limit, `15s` wall-clock timeout, all Linux capabilities dropped (`--cap-drop=ALL`, `no-new-privileges`).
5. **Input/Output Hygiene:** Input files pass ClamAV before entering the sandbox; generated `.xlsx` / `.png` outputs are validated for MIME/size before moving to private R2.

---

## 4. Consequences

- **Positive:** Strong syscall-level isolation without bare-metal KVM operational burden during Sprints 0–6.
- **Trigger to Revisit:** If Phase 2 scale or compliance requires hardware-virtualized guest kernels, migrate the `SandboxRunner` backend to Firecracker microVMs on KVM nodes.
