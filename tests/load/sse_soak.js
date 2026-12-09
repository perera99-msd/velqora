/**
 * k6 SSE Load & Soak Script (Sprint 6 Part B).
 *
 * Usage:
 *   k6 run tests/load/sse_soak.js
 *
 * Environment variables:
 *   VELQORA_BASE_URL     — Gateway base URL (default: http://localhost:8000)
 *   VELQORA_VUS          — Concurrent virtual users (default: 50)
 *   VELQORA_DURATION     — Soak duration (default: 5m)
 *   VELQORA_VIRTUAL_KEY  — Scoped Hub Virtual API Key (Bearer token, preferred)
 *   VELQORA_CSRF_TOKEN   — Optional CSRF token for cookie-session mode
 */

import { check, sleep } from "k6";
import http from "k6/http";

export const options = {
  vus: __ENV.VELQORA_VUS ? parseInt(__ENV.VELQORA_VUS, 10) : 50,
  duration: __ENV.VELQORA_DURATION || "5m",
  thresholds: {
    http_req_failed: ["rate<0.01"],
    http_req_duration: ["p(95)<5000"],
  },
};

const BASE_URL = __ENV.VELQORA_BASE_URL || "http://localhost:8000";
const VIRTUAL_KEY = __ENV.VELQORA_VIRTUAL_KEY || "";
const CSRF_TOKEN = __ENV.VELQORA_CSRF_TOKEN || "";

export default function () {
  const payload = JSON.stringify({
    model: "auto",
    messages: [{ role: "user", content: "k6 concurrent SSE soak check" }],
    stream: true,
    agent_mode: "general",
  });

  const headers = {
    "Content-Type": "application/json",
    Accept: "text/event-stream",
  };
  if (VIRTUAL_KEY) {
    headers["Authorization"] = `Bearer ${VIRTUAL_KEY}`;
  } else {
    headers["Origin"] = "http://localhost:3000";
    headers["X-CSRF-Token"] = CSRF_TOKEN;
  }

  const res = http.post(`${BASE_URL}/v1/chat/completions`, payload, {
    headers,
    timeout: "30s",
  });

  check(res, {
    "status is 200": (r) => r.status === 200,
    "content-type is event-stream": (r) =>
      Boolean(r.headers["Content-Type"]) &&
      r.headers["Content-Type"].includes("text/event-stream"),
    "received SSE [DONE] marker": (r) =>
      Boolean(r.body) && r.body.includes("data: [DONE]"),
  });

  sleep(0.5);
}
