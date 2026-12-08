// Logging in through the real form without the credentials ever appearing in a step title,
// a trace or a report: the values are set inside page.evaluate (whose arguments are not shown
// in step titles), and the suite never records traces of the login.
import { type BrowserContext, type Cookie, type Page, expect, request } from "@playwright/test";

import { credentials } from "./env";
import { API_URL } from "./paths";

/** Waits until React has hydrated the login form (its inputs carry React props). */
async function waitForHydratedForm(page: Page) {
  await page.waitForFunction(() => {
    const el = document.querySelector("#login-email");
    return el !== null && Object.keys(el).some((k) => k.startsWith("__reactProps"));
  });
}

/** Fills and submits /login (already open) with the test account. */
export async function submitLogin(page: Page) {
  const { email, password } = credentials();
  await waitForHydratedForm(page);
  await page.evaluate(
    ({ e, p }) => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
      const set = (selector: string, value: string) => {
        const el = document.querySelector<HTMLInputElement>(selector)!;
        setter.call(el, value);
        el.dispatchEvent(new Event("input", { bubbles: true }));
      };
      set("#login-email", e);
      set("#login-password", p);
    },
    { e: email, p: password },
  );
  await page.getByRole("button", { name: "Log in", exact: true }).click();
}

/** Opens /login (with an optional ?next=) and logs in; resolves once off the login page. */
export async function uiLogin(page: Page, next?: string) {
  await page.goto(next ? `/login?next=${encodeURIComponent(next)}` : "/login");
  await submitLogin(page);
  await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 45_000 });
}

/** Whether the cookies hold a Supabase session. */
export function hasSessionCookie(cookies: readonly Pick<Cookie, "name">[]): boolean {
  return cookies.some((c) => /^sb-.+-auth-token(\.\d+)?$/.test(c.name));
}

/** The access token of the Supabase session cookie (`base64-` + base64url JSON, maybe chunked). */
export function accessTokenFrom(cookies: readonly Pick<Cookie, "name" | "value">[]): string {
  const parts = cookies
    .map((c) => ({ c, m: /^sb-.+-auth-token(?:\.(\d+))?$/.exec(c.name) }))
    .filter((x) => x.m !== null)
    .sort((a, b) => Number(a.m![1] ?? 0) - Number(b.m![1] ?? 0))
    .map((x) => x.c.value);
  if (parts.length === 0) throw new Error("No Supabase session cookie");
  let raw = parts.join("");
  if (raw.startsWith("base64-")) {
    raw = Buffer.from(raw.slice("base64-".length), "base64url").toString("utf8");
  } else {
    raw = decodeURIComponent(raw);
  }
  const session = JSON.parse(raw) as { access_token?: string };
  if (!session.access_token) throw new Error("Session cookie has no access token");
  return session.access_token;
}

/** An API client with the context's current bearer token. Dispose it after use. */
export async function apiFor(context: BrowserContext) {
  const token = accessTokenFrom(await context.cookies());
  return request.newContext({
    baseURL: API_URL,
    extraHTTPHeaders: { Authorization: `Bearer ${token}` },
    timeout: 60_000,
  });
}

/** An API client from a token. */
export async function apiWithToken(token: string) {
  return request.newContext({
    baseURL: API_URL,
    extraHTTPHeaders: { Authorization: `Bearer ${token}` },
    timeout: 60_000,
  });
}

export async function expectSignedInShell(page: Page) {
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
}
