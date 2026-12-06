// "Continue with Google" is hidden unless the Google provider is enabled in Supabase and the
// build sets NEXT_PUBLIC_GOOGLE_AUTH_ENABLED=true. NEXT_PUBLIC_* values are inlined at build
// time, so the env var is referenced literally below.

/** True only for the exact string "true"; unset or anything else hides Google sign-in. */
export function isGoogleAuthEnabled(value: string | null | undefined): boolean {
  return value === "true";
}

/** Whether /login and /signup show "Continue with Google" (off unless explicitly enabled). */
export const GOOGLE_AUTH_ENABLED = isGoogleAuthEnabled(
  process.env.NEXT_PUBLIC_GOOGLE_AUTH_ENABLED,
);
