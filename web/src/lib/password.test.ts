import assert from "node:assert/strict";
import { test } from "node:test";

import { MIN_PASSWORD_LENGTH, passwordProblem } from "./password.ts";

test("a short password is refused", () => {
  assert.match(passwordProblem("short", "short") ?? "", /at least 8/);
  assert.equal(MIN_PASSWORD_LENGTH, 8);
});

test("mismatched confirmation is refused", () => {
  assert.match(passwordProblem("longenough1", "longenough2") ?? "", /do not match/);
});

test("a matching long password is fine", () => {
  assert.equal(passwordProblem("longenough1", "longenough1"), null);
});
