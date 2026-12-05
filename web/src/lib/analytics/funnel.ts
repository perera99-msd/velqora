/**
 * Privacy-Safe Onboarding Funnel Analytics (cookieless, aggregated, IP-anonymized).
 *
 * Invariants:
 * - Tracks ONLY step-level funnel events:
 *     wizard_step_viewed, wizard_step_completed, wizard_step_abandoned, wizard_unlocked
 * - ZERO PII, ZERO API key material, ZERO raw form/input values.
 * - Defaults to a strict no-op provider in `local` and `test` environments.
 */

export type FunnelEventName =
  | "wizard_step_viewed"
  | "wizard_step_completed"
  | "wizard_step_abandoned"
  | "wizard_unlocked";

export interface FunnelEventPayload {
  step: string;
  tier?: 1 | 2;
  provider_id?: string;
  outcome?: string;
  count_bucket?: "0" | "1" | "2" | "3+";
}

export interface FunnelEvent {
  event: FunnelEventName;
  payload: FunnelEventPayload;
  timestamp_bucket: string;
}

export interface FunnelAnalyticsProvider {
  readonly name: string;
  track(event: FunnelEvent): void;
}

const ALLOWED_PAYLOAD_KEYS = new Set([
  "step",
  "tier",
  "provider_id",
  "outcome",
  "count_bucket",
]);

export function sanitizeFunnelPayload(
  raw: FunnelEventPayload
): FunnelEventPayload {
  const clean: FunnelEventPayload = { step: String(raw.step).slice(0, 64) };
  for (const [key, value] of Object.entries(raw)) {
    if (!ALLOWED_PAYLOAD_KEYS.has(key) || value === undefined) {
      continue;
    }
    if (key === "tier" && (value === 1 || value === 2)) {
      clean.tier = value;
    } else if (key === "provider_id" && typeof value === "string") {
      clean.provider_id = value.slice(0, 64);
    } else if (key === "outcome" && typeof value === "string") {
      clean.outcome = value.slice(0, 32);
    } else if (
      key === "count_bucket" &&
      (value === "0" || value === "1" || value === "2" || value === "3+")
    ) {
      clean.count_bucket = value;
    }
  }
  return clean;
}

function minuteBucketIso(): string {
  const d = new Date();
  d.setUTCSeconds(0, 0);
  return d.toISOString();
}

export class NoopFunnelAnalyticsProvider implements FunnelAnalyticsProvider {
  readonly name = "noop";
  track(_event: FunnelEvent): void {
    // Intentionally a no-op in local/test environments.
  }
}

export class BeaconFunnelAnalyticsProvider implements FunnelAnalyticsProvider {
  readonly name = "beacon";
  private readonly endpointUrl: string;

  constructor(endpointUrl: string) {
    this.endpointUrl = endpointUrl;
  }

  track(event: FunnelEvent): void {
    if (typeof navigator === "undefined" || typeof navigator.sendBeacon !== "function") {
      return;
    }
    try {
      const blob = new Blob([JSON.stringify(event)], {
        type: "application/json",
      });
      navigator.sendBeacon(this.endpointUrl, blob);
    } catch {
      // Analytics must never interrupt user onboarding flows.
    }
  }
}

export class FunnelTracker {
  private provider: FunnelAnalyticsProvider;

  constructor(provider?: FunnelAnalyticsProvider) {
    this.provider = provider ?? createDefaultAnalyticsProvider();
  }

  setProvider(provider: FunnelAnalyticsProvider): void {
    this.provider = provider;
  }

  getProviderName(): string {
    return this.provider.name;
  }

  emit(event: FunnelEventName, payload: FunnelEventPayload): void {
    this.provider.track({
      event,
      payload: sanitizeFunnelPayload(payload),
      timestamp_bucket: minuteBucketIso(),
    });
  }
}

export function createDefaultAnalyticsProvider(): FunnelAnalyticsProvider {
  const mode = process.env.NEXT_PUBLIC_ANALYTICS_MODE ?? "noop";
  const endpoint = process.env.NEXT_PUBLIC_ANALYTICS_ENDPOINT ?? "";
  if (mode === "beacon" && endpoint.startsWith("https://")) {
    return new BeaconFunnelAnalyticsProvider(endpoint);
  }
  return new NoopFunnelAnalyticsProvider();
}

export const funnelTracker = new FunnelTracker();
