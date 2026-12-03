# VELQORA k6 SSE Load & Soak Tests (`infra/k6/`)

> **Track Owner:** Track 4 (QA) + Track 2 (Gateway)
> **Sprint Target:** Sprint 6 (`S6-05`)

Planned scenarios prior to Phase 2 Public Launch:

1. **Concurrent Long-Lived SSE Streams:** Hundreds of simultaneous `/v1/threads/{id}/messages` streams against `mock-server`.
2. **Slow Clients & Backpressure:** Throttled readers verifying bounded memory and worker stability.
3. **Abrupt Disconnect Cleanup:** Mid-stream socket drops asserting clean upstream cancellation and Redis resource release.
