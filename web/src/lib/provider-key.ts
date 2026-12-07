// Rules for the Apify connection settings page (pure, so they can be unit tested with node --test).
// Relative imports: node --test erases type-only imports and cannot resolve the "@/" alias.
import type { ConsentStatus } from "../api/types.gen.ts";
import { ONBOARDING_PATH, SIGNUP_PATH } from "./auth-paths.ts";
import { SETTINGS_CONSENT_PATH } from "./consent.ts";

export const SETTINGS_PROVIDER_KEY_PATH = "/settings/provider-key";

export const PROVIDER_RUNS_PURPOSE = "provider_runs";

/**
 * The consent page for `provider_runs`, returning to `next` (a local path) only once that
 * purpose is granted.
 */
export function providerKeyConsentHref(next: string = SETTINGS_PROVIDER_KEY_PATH): string {
  return `${SETTINGS_CONSENT_PATH}?${new URLSearchParams({
    next,
    purpose: PROVIDER_RUNS_PURPOSE,
  }).toString()}`;
}

/**
 * Where a Student without `provider_runs` consent is sent from the settings page; the consent
 * page returns here only once that purpose is granted.
 */
export const PROVIDER_KEY_CONSENT_REDIRECT = providerKeyConsentHref();

/** Onboarding opened directly at its optional Apify step (`?step=apify`). */
export const ONBOARDING_STEP_PARAM = "step";
export const ONBOARDING_APIFY_STEP = "apify";
export const ONBOARDING_APIFY_PATH = `${ONBOARDING_PATH}?${ONBOARDING_STEP_PARAM}=${ONBOARDING_APIFY_STEP}`;

/** The same, from onboarding's Apify step: the consent page returns to that step. */
export const ONBOARDING_APIFY_CONSENT_REDIRECT = providerKeyConsentHref(ONBOARDING_APIFY_PATH);

/** Whether onboarding opens at the Apify step: only `step=apify` (the first value). */
export function opensAtApifyStep(value: string | string[] | null | undefined): boolean {
  return (Array.isArray(value) ? value[0] : value) === ONBOARDING_APIFY_STEP;
}

export const APIFY_CONSOLE_URL = "https://console.apify.com/";
export const APIFY_TOKENS_URL = "https://console.apify.com/settings/integrations";

export const TOKEN_MIN_LENGTH = 8;
export const TOKEN_MAX_LENGTH = 200;
export const TOKEN_EMPTY_MESSAGE = "Paste your Apify token.";
/** Same text as the API's 422 for a malformed token. */
export const TOKEN_FORMAT_MESSAGE =
  "This doesn't look like an Apify token: it must be 8 to 200 characters with no spaces or special characters. Copy it again from the Apify console.";
/** Printable ASCII without spaces, as the API requires. */
const TOKEN_CHARS = /^[\x21-\x7e]+$/;
export const INVALID_TOKEN_FALLBACK =
  "Apify didn't accept this token. Check that you copied it fully and that it hasn't expired.";
export const PROVIDER_UNAVAILABLE_MESSAGE =
  "Apify could not be reached. Try again in a few minutes.";
export const CREDENTIALS_UNAVAILABLE_MESSAGE =
  "Saving your Apify connection is temporarily unavailable. Try again later.";
export const SAVE_FAILED_MESSAGE = "Could not save your token. Try again.";

/** A message to show before sending, or null when the trimmed token may be sent. */
export function precheckToken(token: string): string | null {
  const trimmed = token.trim();
  if (!trimmed) return TOKEN_EMPTY_MESSAGE;
  if (
    trimmed.length < TOKEN_MIN_LENGTH ||
    trimmed.length > TOKEN_MAX_LENGTH ||
    !TOKEN_CHARS.test(trimmed)
  ) {
    return TOKEN_FORMAT_MESSAGE;
  }
  return null;
}

/** The paste form is offered only once `provider_runs` consent is granted on the current text. */
export function hasProviderRunsConsent(purposes: readonly ConsentStatus[]): boolean {
  return purposes.some((p) => p.purpose === PROVIDER_RUNS_PURPOSE && p.status === "granted");
}

/** The masked hint for a stored key: "••••" + its last four characters. */
export function maskedHint(last4: string | null | undefined): string {
  return `••••${last4 ?? ""}`;
}

function problemType(problem: unknown): string | null {
  if (!problem || typeof problem !== "object" || !("type" in problem)) return null;
  const type = (problem as { type: unknown }).type;
  return typeof type === "string" ? type : null;
}

function tokenFieldError(problem: unknown): string | null {
  const errors =
    problem && typeof problem === "object" && "errors" in problem
      ? (problem as { errors: unknown }).errors
      : undefined;
  if (!Array.isArray(errors)) return null;
  for (const err of errors) {
    if (!err || typeof err !== "object") continue;
    const { loc, msg } = err as { loc?: unknown; msg?: unknown };
    if (!Array.isArray(loc) || !loc.map(String).includes("token")) continue;
    return typeof msg === "string" && msg.trim() ? msg.trim() : INVALID_TOKEN_FALLBACK;
  }
  return null;
}

export type SaveOutcome =
  | { kind: "consent-required"; redirect: string }
  | { kind: "field"; message: string }
  | { kind: "form"; message: string };

/** What to do with a failed `PUT /provider-key` (status plus problem+json body). */
export function saveFailure(status: number | undefined, problem: unknown): SaveOutcome {
  const type = problemType(problem);
  if (status === 403 && type === "/problems/consent-required") {
    return { kind: "consent-required", redirect: PROVIDER_KEY_CONSENT_REDIRECT };
  }
  if (status === 422) {
    return { kind: "field", message: tokenFieldError(problem) ?? INVALID_TOKEN_FALLBACK };
  }
  if (status === 503 && type === "/problems/provider-unavailable") {
    return { kind: "form", message: PROVIDER_UNAVAILABLE_MESSAGE };
  }
  if (status === 503 && type === "/problems/credentials-unavailable") {
    return { kind: "form", message: CREDENTIALS_UNAVAILABLE_MESSAGE };
  }
  return { kind: "form", message: SAVE_FAILED_MESSAGE };
}

/** User-facing names: the routes and API keep "provider key". */
export const APIFY_CONNECTION_TITLE = "Apify connection";
export const CONNECT_APIFY_TITLE = "Connect Apify";
export const CONNECT_APIFY_OPTIONAL_TITLE = "Connect Apify (optional)";

/** The feed banner for a Student without a key, and its per-session dismissal. */
export const APIFY_BANNER_MESSAGE =
  "Connect Apify to collect fresh jobs matched to your preferences.";
export const APIFY_BANNER_DISMISSED_KEY = "careerlaunch.apify-banner-dismissed";

/**
 * Whether the feed shows the "Connect Apify" banner: only once the key status is known to be
 * "no key" (`hasKey` false; null while loading or when it could not be read) and the Student
 * has not dismissed it this session.
 */
export function showApifyBanner(hasKey: boolean | null, dismissed: boolean): boolean {
  return hasKey === false && !dismissed;
}

/** Where the landing page's "Bring your own Apify key" card leads. */
export function apifyFeatureHref(signedIn: boolean): string {
  return signedIn ? SETTINGS_PROVIDER_KEY_PATH : SIGNUP_PATH;
}
