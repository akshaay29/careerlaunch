// Route names shared by the proxy, pages and route handlers.

export const LOGIN_PATH = "/login";
export const SIGNUP_PATH = "/signup";
export const ONBOARDING_PATH = "/onboarding";
export const AUTH_ERROR_PATH = "/auth/error";
/** Ask for a password-reset email. Guest-only. */
export const FORGOT_PASSWORD_PATH = "/forgot-password";
/** Choose a new password. Reached from the reset email, with a recovery session. */
export const RESET_PASSWORD_PATH = "/reset-password";
export const SETTINGS_PATH = "/settings";
/** Browse the shared Listing pool (Story 2.1). */
export const LISTINGS_PATH = "/listings";
/** The signed-in home: setup, top matches, refresh, Tracker summary, deadlines (Release 3). */
export const DASHBOARD_PATH = "/dashboard";
/** Where a signed-in user goes when no safe `?next=` says otherwise. */
export const HOME_PATH = DASHBOARD_PATH;
/** My Listings ranked by Match Score (Story 3.3). */
export const FEED_PATH = "/feed";
/** One saved Application (Story 4.1). */
export const TRACKER_PATH = "/tracker";
/** Shown after an account deletion. Public: the user is already signed out. */
export const ACCOUNT_DELETED_PATH = "/account-deleted";

/** Pages only a signed-in user may see (the proxy redirects others to /login). */
export const PROTECTED_PREFIXES = [
  DASHBOARD_PATH,
  ONBOARDING_PATH,
  SETTINGS_PATH,
  LISTINGS_PATH,
  FEED_PATH,
  TRACKER_PATH,
];

/** Pages a signed-in user is sent away from (to the dashboard). */
export const GUEST_ONLY_PATHS = [LOGIN_PATH, SIGNUP_PATH, FORGOT_PASSWORD_PATH];

export function isProtectedPath(pathname: string): boolean {
  return PROTECTED_PREFIXES.some((p) => pathname === p || pathname.startsWith(`${p}/`));
}

// Control characters (URL parsers strip tabs/newlines, turning "/\t/x" into "//x") and
// backslashes (treated as "/" by URL parsers) are never valid in a destination.
const UNSAFE_CHARS = /[\u0000-\u001f\u007f\\]/;
const PROBE_ORIGIN = "http://x";

/**
 * A post-login destination taken from the URL. Only same-origin absolute paths are allowed,
 * so `?next=` cannot be used as an open redirect. The value is parsed once and the parsed
 * `pathname + search + hash` is returned, so what is checked is what is used. A pathname that
 * normalises to `//...` (`/.//evil.com`, `/%2e//evil.com`, `/a/..//evil.com`) is refused: a
 * browser would read it as a protocol-relative URL to another host.
 */
export function safeNextPath(next: string | null | undefined): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || UNSAFE_CHARS.test(next)) {
    return HOME_PATH;
  }
  let url: URL;
  try {
    url = new URL(next, PROBE_ORIGIN);
  } catch {
    return HOME_PATH;
  }
  if (url.origin !== PROBE_ORIGIN || url.pathname.startsWith("//")) return HOME_PATH;
  return url.pathname + url.search + url.hash;
}

/**
 * Where the proxy sends a SIGNED-IN user, or null to let the request through. The landing page
 * goes home (the dashboard, which itself sends a Student who has not finished onboarding to
 * /onboarding); /login and /signup go to their safe `?next=` (so an already signed-in user
 * following a "log in to continue" link still lands where it pointed), else home.
 */
export function signedInRedirect(pathname: string, search: string): string | null {
  if (pathname === "/") return HOME_PATH;
  if (!GUEST_ONLY_PATHS.includes(pathname)) return null;
  const next = safeNextPath(new URLSearchParams(search).get("next"));
  // Never back to a page that would redirect again (`?next=/login` would loop).
  const nextPath = new URL(next, PROBE_ORIGIN).pathname;
  return nextPath === "/" || GUEST_ONLY_PATHS.includes(nextPath) ? HOME_PATH : next;
}

/** The email OTP types `/auth/confirm` accepts: sign-up confirmation only. */
export const CONFIRM_OTP_TYPES = ["email", "signup"] as const;
export type ConfirmOtpType = (typeof CONFIRM_OTP_TYPES)[number];

export function isConfirmOtpType(type: string | null | undefined): type is ConfirmOtpType {
  return (CONFIRM_OTP_TYPES as readonly string[]).includes(type ?? "");
}

/**
 * Where a "Log in again" link goes: the login page, coming back to `path` (the current page)
 * afterwards. `path` goes through {@link safeNextPath}.
 */
export function loginAgainHref(path: string | null | undefined): string {
  return `${LOGIN_PATH}?next=${encodeURIComponent(safeNextPath(path))}`;
}
