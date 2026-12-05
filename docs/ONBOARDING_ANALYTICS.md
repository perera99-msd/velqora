# VELQORA — Privacy-Safe Onboarding Funnel Analytics Schema

> **Document Owner:** Track 3 (Web Workspace) & Track 1 (Security & Privacy)
> **Implementation:** `web/src/lib/analytics/funnel.ts`

---

## 1. Privacy Invariants

1. **Cookieless & Aggregated:** No tracking cookies, no `localStorage`/`sessionStorage` identifiers, and no cross-session user IDs.
2. **IP-Anonymized:** Any production ingest endpoint discards raw client IPs before storage and aggregates counts per minute bucket (`timestamp_bucket` truncated to `:00` seconds UTC).
3. **Zero PII & Zero Key Material:** Emails, user IDs, raw form inputs, and API keys are strictly prohibited and stripped at runtime by `sanitizeFunnelPayload()`.
4. **No-Op Default in Local/Test:** `createDefaultAnalyticsProvider()` defaults to `NoopFunnelAnalyticsProvider` in `local` and `test` environments (`NEXT_PUBLIC_ANALYTICS_MODE=noop`). Production opt-in uses `BeaconFunnelAnalyticsProvider` (`NEXT_PUBLIC_ANALYTICS_MODE=beacon` with an explicit `https://` `NEXT_PUBLIC_ANALYTICS_ENDPOINT`).

---

## 2. Event Catalog

| Event Name | Trigger |
| :--- | :--- |
| `wizard_step_viewed` | User views a provider setup step in the Onboarding Wizard |
| `wizard_step_completed` | User saves a key or completes an inline `Test key` check |
| `wizard_step_abandoned` | User leaves the Onboarding Wizard before completing a step or unlocking the workspace |
| `wizard_unlocked` | User reaches >= 2 active Mandatory Starter (Tier 1) keys and unlocks the workspace |

---

## 3. Strictly Allowlisted Payload Schema

```json
{
  "event": "wizard_step_completed",
  "payload": {
    "step": "groq",
    "tier": 1,
    "provider_id": "groq",
    "outcome": "ok",
    "count_bucket": "2"
  },
  "timestamp_bucket": "2026-12-05T04:00:00.000Z"
}
```

| Field | Type | Constraints |
| :--- | :--- | :--- |
| `step` | `string` (required) | Max 64 chars (provider ID, `"test_key"`, `"workspace_gate"`, `"onboarding_wizard"`) |
| `tier` | `1 \| 2` (optional) | Provider tier |
| `provider_id` | `string` (optional) | Max 64 chars, catalog provider identifier only |
| `outcome` | `string` (optional) | Normalized test outcome (`ok`, `invalid`, `rate_limited`, `provider_error`, `timeout`) |
| `count_bucket` | `"0" \| "1" \| "2" \| "3+"` (optional) | Coarse Tier 1 count bucket |
| `timestamp_bucket` | `string` (ISO-8601 UTC) | Truncated to minute granularity (`:00.000Z`) |
