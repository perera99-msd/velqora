/**
 * Non-sensitive cookie consent preference storage (Sprint 7).
 *
 * Security invariant:
 * - Stores ONLY `{ essential: true, analytics: boolean, updated_at: string }`.
 * - Never writes on mount/read; only writes on explicit user action.
 * - Never stores session cookies, CSRF tokens, API keys, or PII.
 */

export const COOKIE_CONSENT_STORAGE_KEY = "velqora_cookie_consent";

export interface CookieConsentPreference {
  essential: true;
  analytics: boolean;
  updated_at: string;
}

export function readCookieConsent(): CookieConsentPreference | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    const raw = window.localStorage.getItem(COOKIE_CONSENT_STORAGE_KEY);
    if (!raw) {
      return null;
    }
    const parsed = JSON.parse(raw) as Partial<CookieConsentPreference>;
    if (
      parsed.essential === true &&
      typeof parsed.analytics === "boolean" &&
      typeof parsed.updated_at === "string"
    ) {
      return {
        essential: true,
        analytics: parsed.analytics,
        updated_at: parsed.updated_at,
      };
    }
    return null;
  } catch {
    return null;
  }
}

export function saveCookieConsent(analytics: boolean): CookieConsentPreference {
  const pref: CookieConsentPreference = {
    essential: true,
    analytics,
    updated_at: new Date().toISOString(),
  };
  if (typeof window !== "undefined") {
    try {
      window.localStorage.setItem(COOKIE_CONSENT_STORAGE_KEY, JSON.stringify(pref));
    } catch {
      // Ignore storage quota errors gracefully
    }
  }
  return pref;
}

export function clearCookieConsent(): void {
  if (typeof window === "undefined") {
    return;
  }
  try {
    window.localStorage.removeItem(COOKIE_CONSENT_STORAGE_KEY);
  } catch {
    // Ignore storage access errors
  }
}
