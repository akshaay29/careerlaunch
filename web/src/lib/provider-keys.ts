// Rules for the Apify key pool on the Apify connection page (spec-apify-key-pool). Pure, so they
// can be unit tested with node --test. Relative imports: node --test erases type-only imports
// and cannot resolve the "@/" alias.
import type { ConsentStatus, ProviderKeyOut, ProviderKeyPool } from "../api/types.gen.ts";
import {
  hasProviderRunsConsent,
  PROVIDER_KEY_CONSENT_REDIRECT,
  PROVIDER_UNAVAILABLE_MESSAGE,
  CREDENTIALS_UNAVAILABLE_MESSAGE,
  INVALID_TOKEN_FALLBACK,
} from "./provider-key.ts";
import { MONTHLY_MAX, MONTHLY_MIN, formatDate, formatUsd, parseUsd } from "./provider-usage.ts";

/** The API's limit (also read from `max_keys`, which wins). */
export const DEFAULT_MAX_KEYS = 5;
export const LABEL_MAX_LENGTH = 40;

export const LABEL_TOO_LONG_MESSAGE = `Use at most ${LABEL_MAX_LENGTH} characters for the label.`;
export const LABEL_CHARS_MESSAGE = "The label can't contain control characters.";
export const LABEL_EMPTY_MESSAGE = "Enter a label.";
export const KEY_LIMIT_MESSAGE = "You already have the maximum number of Apify keys. Remove one to add another.";
export const DUPLICATE_KEY_MESSAGE =
  "That Apify account is already connected. Its credit is per account, so adding it twice gives you nothing more.";
export const KEY_UNREADABLE_MESSAGE =
  "This key can no longer be read. Enter its token again with Replace token.";
export const KEY_NOT_FOUND_MESSAGE = "That key is no longer in your list. Your list was updated.";
export const KEY_IN_USE_MESSAGE = "This key has a run in progress. Try again when it finishes.";
export const KEY_CONFLICT_MESSAGE = "Your keys changed meanwhile. Your list was updated; try again.";
export const KEY_ACTION_FAILED_MESSAGE = "That didn't work. Try again.";
export const ADD_FAILED_MESSAGE = "Could not add this key. Try again.";
export const CAP_NUMBER_MESSAGE = "Enter an amount in US dollars, like 4.00.";
export const CAP_RANGE_MESSAGE = `The monthly cap must be between USD ${MONTHLY_MIN.toFixed(2)} and ${MONTHLY_MAX}.`;
export const KEY_TERMS_NOTE = "Use only Apify accounts you own, and keep to Apify's terms.";

/** The label as the API will store it: trimmed, inner whitespace collapsed. */
export function normalizeLabel(raw: string): string {
  return raw.replace(/\s+/g, " ").trim();
}

const CONTROL_CHARS = /[\u0000-\u001f\u007f-\u009f]/;

/** A message to show before sending, or null. A blank label is allowed when `required` is false
 * (the API names the key "Key <slot>"). */
export function precheckLabel(raw: string, required = false): string | null {
  if (CONTROL_CHARS.test(raw)) return LABEL_CHARS_MESSAGE;
  const label = normalizeLabel(raw);
  if (!label) return required ? LABEL_EMPTY_MESSAGE : null;
  if (label.length > LABEL_MAX_LENGTH) return LABEL_TOO_LONG_MESSAGE;
  return null;
}

/** Whether another key may be added. `max` is the API's `max_keys`. */
export function canAddKey(count: number, max: number | null | undefined = DEFAULT_MAX_KEYS): boolean {
  return count < (max && max > 0 ? max : DEFAULT_MAX_KEYS);
}

/** "2 of 5 keys". */
export function keyCountText(count: number, max: number | null | undefined = DEFAULT_MAX_KEYS): string {
  return `${count} of ${max && max > 0 ? max : DEFAULT_MAX_KEYS} keys`;
}

export type BadgeTone = "success" | "warning" | "destructive" | "muted";
export type KeyBadge = { text: string; tone: BadgeTone };

/** The badges of a key: its health, plus "Disabled" when switched off. A healthy key that is
 * on is "Valid". */
export function keyBadges(
  key: Pick<ProviderKeyOut, "enabled" | "status">,
): KeyBadge[] {
  const badges: KeyBadge[] = [];
  switch (key.status) {
    case "ok":
      if (key.enabled) badges.push({ text: "Valid", tone: "success" });
      break;
    case "invalid":
      badges.push({ text: "Invalid", tone: "destructive" });
      break;
    case "exhausted":
      badges.push({ text: "Out of credit", tone: "warning" });
      break;
    case "not_permitted":
      badges.push({ text: "Not permitted", tone: "destructive" });
      break;
    case "blocked":
      badges.push({ text: "Blocked", tone: "destructive" });
      break;
    case "needs_reentry":
      badges.push({ text: "Re-enter token", tone: "destructive" });
      break;
    default:
      badges.push({ text: "Unknown", tone: "muted" });
  }
  if (!key.enabled) badges.push({ text: "Disabled", tone: "muted" });
  return badges;
}

const STATUS_DETAIL: Record<string, string> = {
  invalid: "Apify no longer accepts this token. Re-check it, or replace the token.",
  not_permitted:
    "This token isn't allowed to run the collection actor. Give it the Run permission on the approved actors, then replace it.",
  blocked: "Apify refused to run collection for this account. Check the account, then re-check the key.",
  needs_reentry: "This token can no longer be read, so collection can't use it. Replace the token.",
};

/** One plain sentence about a key that is not healthy, or null when nothing needs saying. */
export function keyDetail(
  key: Pick<ProviderKeyOut, "status" | "status_until">,
): string | null {
  if (key.status === "exhausted") {
    return key.status_until
      ? `Its Apify credit is used up. It is used again from ${formatDate(key.status_until)}.`
      : "Its Apify credit is used up.";
  }
  return STATUS_DETAIL[key.status] ?? null;
}

/** "USD 0.31 spent of USD 4.00 this month (UTC) · USD 3.64 left". */
export function keySpendLine(
  key: Pick<
    ProviderKeyOut,
    "spent_usd" | "monthly_cap_usd" | "remaining_usd" | "monthly_cap_is_default"
  >,
): string {
  const cap = `${formatUsd(key.monthly_cap_usd)}${key.monthly_cap_is_default ? " (default cap)" : ""}`;
  return `${formatUsd(key.spent_usd)} spent of ${cap} this month (UTC) · ${formatUsd(key.remaining_usd)} left on this key`;
}

/** The share of a key's cap that is spent (0..1), for a meter. */
export function spendFraction(key: Pick<ProviderKeyOut, "spent_usd" | "monthly_cap_usd">): number {
  if (!(key.monthly_cap_usd > 0)) return 0;
  return Math.min(1, Math.max(0, key.spent_usd / key.monthly_cap_usd));
}

/** "2 of 3 keys can run · USD 5.70 left across your keys, of USD 8.00 this month". The total
 * is spread over the keys: one run uses a single key, so it can't be spent as one sum. */
export function poolSummary(
  pool: Pick<ProviderKeyPool, "keys" | "usable_keys" | "budget_left_usd" | "monthly_cap_usd">,
): string {
  const n = pool.keys.length;
  if (n === 0) return "No keys yet.";
  return `${pool.usable_keys} of ${n} key${n === 1 ? "" : "s"} can run · ${formatUsd(pool.budget_left_usd)} left${n > 1 ? " across your keys" : ""}, of ${formatUsd(pool.monthly_cap_usd)} this month`;
}

/** The key the next run would use, by label, or null. */
export function nextKeyLabel(
  pool: Pick<ProviderKeyPool, "keys" | "next_key_id">,
): string | null {
  if (!pool.next_key_id) return null;
  return pool.keys.find((k) => k.id === pool.next_key_id)?.label ?? null;
}

/** Whether the pool has a key a run can use (the dashboard, the tour). */
export function hasUsableKey(pool: Pick<ProviderKeyPool, "usable_keys"> | null | undefined): boolean {
  return (pool?.usable_keys ?? 0) > 0;
}

export type CapCheck =
  | { ok: true; value: number | null }
  | { ok: false; message: string };

/** The cap form: blank resets to the default (null). `perRun` (when known) is the floor. */
export function precheckKeyCap(raw: string, perRun?: number | null): CapCheck {
  if (!raw.trim()) return { ok: true, value: null };
  const value = parseUsd(raw);
  if (value === null) return { ok: false, message: CAP_NUMBER_MESSAGE };
  if (value < MONTHLY_MIN || value > MONTHLY_MAX) return { ok: false, message: CAP_RANGE_MESSAGE };
  if (perRun && value < perRun) {
    return {
      ok: false,
      message: `The monthly cap must be at least your per-run cap (${formatUsd(perRun)}).`,
    };
  }
  return { ok: true, value };
}

/** What the cap input starts with: the current cap, or blank for the default. */
export function capInputValue(
  key: Pick<ProviderKeyOut, "monthly_cap_usd" | "monthly_cap_is_default">,
): string {
  return key.monthly_cap_is_default ? "" : key.monthly_cap_usd.toFixed(2);
}

function str(problem: unknown, name: string): string | null {
  if (!problem || typeof problem !== "object" || !(name in problem)) return null;
  const v = (problem as Record<string, unknown>)[name];
  return typeof v === "string" ? v : null;
}

/** The first error message whose location includes `field`, or null. `fallback` when it has
 * no text of its own. */
function fieldMessage(problem: unknown, field: string, fallback: string): string | null {
  const errors =
    problem && typeof problem === "object" && "errors" in problem
      ? (problem as { errors: unknown }).errors
      : undefined;
  if (!Array.isArray(errors)) return null;
  for (const err of errors) {
    if (!err || typeof err !== "object") continue;
    const { loc, msg } = err as { loc?: unknown; msg?: unknown };
    if (!Array.isArray(loc) || !loc.map(String).includes(field)) continue;
    return typeof msg === "string" && msg.trim() ? msg.trim() : fallback;
  }
  return null;
}

export type KeyFailure =
  | { kind: "consent-required"; redirect: string }
  | { kind: "signed-out" }
  | { kind: "field"; field: "token" | "label" | "cap"; message: string }
  | { kind: "form"; message: string; refresh?: boolean };

/** A 409 from any key endpoint. `key_limit`, `duplicate_key` and `key_in_use` have their own
 * words; any other 409 is "your keys changed": the list is read again and the Student retries. */
function conflict(problem: unknown): KeyFailure {
  const reason = str(problem, "reason");
  if (reason === "key_limit") return { kind: "form", message: KEY_LIMIT_MESSAGE, refresh: true };
  if (reason === "duplicate_key") return { kind: "field", field: "token", message: DUPLICATE_KEY_MESSAGE };
  if (reason === "key_in_use") return { kind: "form", message: KEY_IN_USE_MESSAGE, refresh: true };
  return { kind: "form", message: KEY_CONFLICT_MESSAGE, refresh: true };
}

const NOT_FOUND: KeyFailure = { kind: "form", message: KEY_NOT_FOUND_MESSAGE, refresh: true };

function unavailable(status: number | undefined, problem: unknown): KeyFailure | null {
  if (status !== 503) return null;
  const type = str(problem, "type");
  return {
    kind: "form",
    message:
      type === "/problems/credentials-unavailable"
        ? CREDENTIALS_UNAVAILABLE_MESSAGE
        : PROVIDER_UNAVAILABLE_MESSAGE,
  };
}

/** A failed add (`POST /provider-keys`) or token replace (`PUT /provider-keys/{id}/token`). */
export function addFailure(status: number | undefined, problem: unknown): KeyFailure {
  if (status === 401) return { kind: "signed-out" };
  if (status === 403 && str(problem, "type") === "/problems/consent-required") {
    return { kind: "consent-required", redirect: PROVIDER_KEY_CONSENT_REDIRECT };
  }
  if (status === 409) return conflict(problem);
  if (status === 404) return NOT_FOUND;
  if (status === 422) {
    const label = fieldMessage(problem, "label", LABEL_TOO_LONG_MESSAGE);
    if (label) return { kind: "field", field: "label", message: label };
    return {
      kind: "field",
      field: "token",
      message: fieldMessage(problem, "token", INVALID_TOKEN_FALLBACK) ?? INVALID_TOKEN_FALLBACK,
    };
  }
  return unavailable(status, problem) ?? { kind: "form", message: ADD_FAILED_MESSAGE };
}

/** A failed rename, enable or disable, or cap change (`PATCH /provider-keys/{id}`). */
export function updateFailure(status: number | undefined, problem: unknown): KeyFailure {
  if (status === 401) return { kind: "signed-out" };
  if (status === 404) return NOT_FOUND;
  if (status === 409) return conflict(problem);
  if (status === 422) {
    const label = fieldMessage(problem, "label", LABEL_TOO_LONG_MESSAGE);
    if (label) return { kind: "field", field: "label", message: label };
    const cap = fieldMessage(problem, "monthly_cap_usd", CAP_RANGE_MESSAGE);
    if (cap) return { kind: "field", field: "cap", message: cap };
  }
  return { kind: "form", message: KEY_ACTION_FAILED_MESSAGE };
}

/** A failed re-check (`POST /provider-keys/{id}/validate`). */
export function validateFailure(status: number | undefined, problem: unknown): KeyFailure {
  if (status === 401) return { kind: "signed-out" };
  if (status === 404) return NOT_FOUND;
  if (status === 409) {
    // "Unreadable" is this key's own state (replace the token); anything else is a stale list.
    return str(problem, "type") === "/problems/provider-key-unreadable"
      ? { kind: "form", message: KEY_UNREADABLE_MESSAGE, refresh: true }
      : conflict(problem);
  }
  return unavailable(status, problem) ?? { kind: "form", message: KEY_ACTION_FAILED_MESSAGE };
}

/** The result of a re-check, in a sentence for the live region. */
export function validateResult(key: Pick<ProviderKeyOut, "label" | "status">): string {
  return key.status === "ok"
    ? `${key.label}: Apify accepted this key.`
    : `${key.label}: Apify did not accept this key.`;
}

export const KEYS_SPREAD_NOTE = "A run uses one key at a time, so what is left is spread over your keys.";
export const CONSENT_CHECK_FAILED_MESSAGE =
  "Could not check your consent for provider runs, so adding a key is paused. Try again.";

/** How Apify looks for this Student: no key, a key a run can use, or keys that all are off,
 * invalid or out of credit ("stalled"). */
export type ApifyKeyState = "none" | "connected" | "stalled";

export function apifyKeyState(
  pool: Pick<ProviderKeyPool, "keys" | "usable_keys"> | null | undefined,
): ApifyKeyState {
  if (!pool || pool.keys.length === 0) return "none";
  return pool.usable_keys > 0 ? "connected" : "stalled";
}

/** The consent read, kept apart from the key read: "unknown" when it could not be read. */
export type ConsentState = "granted" | "missing" | "unknown";

/** The consent read's result as a state: a failed read is "unknown", never "missing". */
export function consentStateOf(result: {
  data?: { purposes: readonly ConsentStatus[] } | null;
}): ConsentState {
  if (!result.data) return "unknown";
  return hasProviderRunsConsent(result.data.purposes) ? "granted" : "missing";
}
