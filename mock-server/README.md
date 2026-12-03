# VELQORA Deterministic Mock Provider Server (`mock-server/`)

> **Track Owner:** Track 2 (Gateway, Routing & Agents) + Track 4 (QA)
> **Purpose:** Deterministically simulates upstream AI provider successes and failure modes without burning real quotas.

## Supported Scenarios (`model` field or `X-Mock-Scenario` header)

| Scenario | Behavior |
| :--- | :--- |
| `mock-ok` | Standard JSON completion or multi-chunk SSE stream ending with `data: [DONE]` |
| `mock-429-rpm` | HTTP `429` with `Retry-After: 60` (`rate_limit_rpm`) |
| `mock-429-rpd` | HTTP `429` with `Retry-After: 86400` (`quota_exhausted_rpd`) |
| `mock-401` | HTTP `401` (`invalid_api_key`) |
| `mock-503` | HTTP `503` with `Retry-After: 15` (`provider_unavailable`) |
| `mock-slow-ttft` | Delays `X-Mock-Delay-Ms` (default `2500` ms) before responding |
| `mock-midstream-error` | Streams 3 SSE chunks then emits mid-stream error event without `[DONE]` |
| `mock-malformed-json` | Returns HTTP `200` broken JSON body or malformed SSE chunk |

## Local Run

```bash
uvicorn app.main:app --reload --port 8090
```
