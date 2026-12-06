// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import { isGoogleAuthEnabled } from "./google-auth.ts";

test("Google sign-in is off when the flag is unset", () => {
  assert.equal(isGoogleAuthEnabled(undefined), false);
  assert.equal(isGoogleAuthEnabled(null), false);
  assert.equal(isGoogleAuthEnabled(""), false);
});

test("Google sign-in is on only for the exact string 'true'", () => {
  assert.equal(isGoogleAuthEnabled("true"), true);
  for (const value of ["TRUE", "True", "1", "yes", " true", "true ", "false"]) {
    assert.equal(isGoogleAuthEnabled(value), false, value);
  }
});
