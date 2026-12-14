// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  isConfirmOtpType,
  isProtectedPath,
  HOME_PATH,
  loginAgainHref,
  safeNextPath,
  signedInRedirect,
} from "./auth-paths.ts";

test("unsafe next values fall back to the dashboard", () => {
  const unsafe = [
    null,
    undefined,
    "",
    "https://evil.com",
    "//evil.com",
    "/\\evil.com",
    "/\t/evil.com",
    "/\n/evil.com",
    "/\r/evil.com",
    "/\u0000/evil.com",
    "/ok\\..\\evil",
    "onboarding",
  ];
  for (const next of unsafe) {
    assert.equal(safeNextPath(next), HOME_PATH, JSON.stringify(next));
  }
});

test("paths that normalise to a protocol-relative //host fall back to the dashboard", () => {
  const unsafe = [
    "/.//evil.com",
    "/..//evil.com",
    "/%2e//evil.com",
    "/%2E//evil.com",
    "/a/..//evil.com",
    "/a/%2e%2e//evil.com",
    "/././/evil.com/x?y=1#z",
  ];
  for (const next of unsafe) {
    assert.equal(safeNextPath(next), HOME_PATH, next);
  }
});

test("same-origin paths pass through", () => {
  assert.equal(safeNextPath("/onboarding/x?y=1"), "/onboarding/x?y=1");
  assert.equal(safeNextPath("/"), "/");
  assert.equal(safeNextPath("/tracker/new#form"), "/tracker/new#form");
});

test("the parsed path is returned, not the raw value", () => {
  assert.equal(safeNextPath("/a/../settings"), "/settings");
  assert.equal(safeNextPath("/./feed?x=1"), "/feed?x=1");
  assert.equal(safeNextPath("/listings?q=a b"), "/listings?q=a%20b");
});

test("/auth/confirm accepts only sign-up confirmation token types", () => {
  assert.equal(isConfirmOtpType("email"), true);
  assert.equal(isConfirmOtpType("signup"), true);
  for (const type of ["magiclink", "recovery", "invite", "email_change", "", "EMAIL", null, undefined]) {
    assert.equal(isConfirmOtpType(type), false, String(type));
  }
});

test("Log in again keeps the current page as next", () => {
  assert.equal(loginAgainHref("/tracker/new"), "/login?next=%2Ftracker%2Fnew");
  assert.equal(loginAgainHref("/listings?q=go"), "/login?next=%2Flistings%3Fq%3Dgo");
  assert.equal(loginAgainHref("//evil.com"), "/login?next=%2Fdashboard");
  assert.equal(loginAgainHref(null), "/login?next=%2Fdashboard");
});

test("dashboard, onboarding, settings, listings, feed and tracker pages are protected", () => {
  for (const path of [
    "/dashboard",
    "/onboarding",
    "/onboarding/x",
    "/settings",
    "/settings/consent",
    "/listings",
    "/listings/0193a1b2-0000-7000-8000-000000000001",
    "/feed",
    "/tracker",
    "/tracker/0193a1b2-0000-7000-8000-000000000001",
  ]) {
    assert.equal(isProtectedPath(path), true, path);
  }
  for (const path of ["/", "/dashboardx", "/login", "/signup", "/settingsx", "/listingsx", "/feedx", "/trackerx", "/auth/error"]) {
    assert.equal(isProtectedPath(path), false, path);
  }
});

test("a signed-in user's home is the dashboard", () => {
  assert.equal(HOME_PATH, "/dashboard");
  assert.equal(safeNextPath(null), "/dashboard");
});

test("a signed-in user is sent on from the landing page and the guest-only pages", () => {
  assert.equal(signedInRedirect("/", ""), HOME_PATH);
  assert.equal(signedInRedirect("/", "?next=/tracker"), HOME_PATH);
  assert.equal(signedInRedirect("/login", ""), HOME_PATH);
  assert.equal(signedInRedirect("/login", "?next=%2Ftracker%3Fview%3Dboard"), "/tracker?view=board");
  assert.equal(signedInRedirect("/signup", "?next=/settings/skills"), "/settings/skills");
  // Unsafe or looping destinations go home.
  assert.equal(signedInRedirect("/login", "?next=https://evil.com"), HOME_PATH);
  assert.equal(signedInRedirect("/login", "?next=//evil.com"), HOME_PATH);
  assert.equal(signedInRedirect("/login", "?next=/login"), HOME_PATH);
  assert.equal(signedInRedirect("/signup", "?next=/login%3Fnext%3D/x"), HOME_PATH);
  assert.equal(signedInRedirect("/login", "?next=/"), HOME_PATH);
  // Every other page goes through.
  assert.equal(signedInRedirect("/dashboard", "?next=/tracker"), null);
  assert.equal(signedInRedirect("/tracker", ""), null);
});
test("forgot-password is guest-only; reset-password stays reachable with a recovery session", () => {
  assert.equal(signedInRedirect("/forgot-password", ""), HOME_PATH);
  assert.equal(signedInRedirect("/reset-password", ""), null);
});
