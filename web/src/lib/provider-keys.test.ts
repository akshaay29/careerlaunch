// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import type { ProviderKeyOut } from "../api/types.gen.ts";
import {
  DUPLICATE_KEY_MESSAGE,
  KEY_LIMIT_MESSAGE,
  KEY_UNREADABLE_MESSAGE,
  LABEL_CHARS_MESSAGE,
  LABEL_EMPTY_MESSAGE,
  LABEL_TOO_LONG_MESSAGE,
  addFailure,
  apifyKeyState,
  consentStateOf,
  canAddKey,
  capInputValue,
  hasUsableKey,
  keyBadges,
  keyCountText,
  keyDetail,
  keySpendLine,
  nextKeyLabel,
  normalizeLabel,
  poolSummary,
  precheckKeyCap,
  precheckLabel,
  spendFraction,
  updateFailure,
  validateFailure,
  validateResult,
} from "./provider-keys.ts";
import { PROVIDER_KEY_CONSENT_REDIRECT, PROVIDER_UNAVAILABLE_MESSAGE } from "./provider-key.ts";

function key(over: Partial<ProviderKeyOut> = {}): ProviderKeyOut {
  return {
    id: "k1",
    label: "Main key",
    slot: 1,
    last4: "wXyZ",
    enabled: true,
    status: "ok",
    status_until: null,
    usable: true,
    is_primary: true,
    validated_at: "2026-12-17T10:00:00Z",
    created_at: "2026-12-17T10:00:00Z",
    monthly_cap_usd: 4,
    monthly_cap_is_default: true,
    spent_usd: 0.31,
    committed_usd: 0.36,
    remaining_usd: 3.64,
    ...over,
  };
}

test("labels are normalised and checked", () => {
  assert.equal(normalizeLabel("  My   second\tkey "), "My second key");
  assert.equal(precheckLabel(""), null);
  assert.equal(precheckLabel("   "), null);
  assert.equal(precheckLabel("   ", true), LABEL_EMPTY_MESSAGE);
  assert.equal(precheckLabel("Main"), null);
  assert.equal(precheckLabel("a".repeat(40)), null);
  assert.equal(precheckLabel("a".repeat(41)), LABEL_TOO_LONG_MESSAGE);
  assert.equal(precheckLabel("bad\u0007label"), LABEL_CHARS_MESSAGE);
  // inner whitespace is collapsed before the length counts
  assert.equal(precheckLabel(`${"a".repeat(20)}      ${"b".repeat(19)}`), null);
});

test("the limit of keys", () => {
  assert.equal(canAddKey(0), true);
  assert.equal(canAddKey(4), true);
  assert.equal(canAddKey(5), false);
  assert.equal(canAddKey(5, 6), true);
  assert.equal(canAddKey(3, 3), false);
  assert.equal(canAddKey(4, null), true);
  assert.equal(keyCountText(2), "2 of 5 keys");
  assert.equal(keyCountText(1, 7), "1 of 7 keys");
});

test("status badges", () => {
  assert.deepEqual(keyBadges(key()), [{ text: "Valid", tone: "success" }]);
  assert.deepEqual(keyBadges(key({ enabled: false })), [{ text: "Disabled", tone: "muted" }]);
  assert.deepEqual(keyBadges(key({ status: "invalid" })), [{ text: "Invalid", tone: "destructive" }]);
  assert.deepEqual(keyBadges(key({ status: "invalid", enabled: false })), [
    { text: "Invalid", tone: "destructive" },
    { text: "Disabled", tone: "muted" },
  ]);
  assert.deepEqual(keyBadges(key({ status: "exhausted" })), [{ text: "Out of credit", tone: "warning" }]);
  assert.equal(keyBadges(key({ status: "needs_reentry" }))[0].text, "Re-enter token");
  assert.equal(keyBadges(key({ status: "not_permitted" }))[0].text, "Not permitted");
  assert.equal(keyBadges(key({ status: "blocked" }))[0].text, "Blocked");
});

test("a sentence for an unhealthy key", () => {
  assert.equal(keyDetail(key()), null);
  assert.match(keyDetail(key({ status: "invalid" })) ?? "", /no longer accepts/);
  assert.match(keyDetail(key({ status: "needs_reentry" })) ?? "", /Replace the token/);
  assert.equal(
    keyDetail(key({ status: "exhausted", status_until: "2027-01-01T00:00:00Z" })),
    "Its Apify credit is used up. It is used again from 1 Jan 2027.",
  );
  assert.equal(keyDetail(key({ status: "exhausted" })), "Its Apify credit is used up.");
});

test("spend and cap formatting", () => {
  assert.equal(
    keySpendLine(key()),
    "USD 0.31 spent of USD 4.00 (default cap) this month (UTC) · USD 3.64 left on this key",
  );
  assert.equal(
    keySpendLine(key({ monthly_cap_is_default: false, monthly_cap_usd: 2.5, spent_usd: 0, remaining_usd: 2.5 })),
    "USD 0.00 spent of USD 2.50 this month (UTC) · USD 2.50 left on this key",
  );
  assert.equal(spendFraction(key({ spent_usd: 1, monthly_cap_usd: 4 })), 0.25);
  assert.equal(spendFraction(key({ spent_usd: 9, monthly_cap_usd: 4 })), 1);
  assert.equal(spendFraction(key({ monthly_cap_usd: 0 })), 0);
  assert.equal(capInputValue(key()), "");
  assert.equal(capInputValue(key({ monthly_cap_is_default: false, monthly_cap_usd: 2.5 })), "2.50");
});

test("the pooled summary and the next key", () => {
  const pool = {
    keys: [key(), key({ id: "k2", label: "Second", slot: 2, is_primary: false })],
    usable_keys: 2,
    budget_left_usd: 5.7,
    monthly_cap_usd: 8,
    next_key_id: "k2",
    max_keys: 5,
  };
  assert.equal(poolSummary(pool), "2 of 2 keys can run · USD 5.70 left across your keys, of USD 8.00 this month");
  assert.equal(poolSummary({ ...pool, keys: [key()], usable_keys: 1 }), "1 of 1 key can run · USD 5.70 left, of USD 8.00 this month");
  assert.equal(poolSummary({ ...pool, keys: [], usable_keys: 0 }), "No keys yet.");
  assert.equal(nextKeyLabel(pool), "Second");
  assert.equal(nextKeyLabel({ ...pool, next_key_id: null }), null);
  assert.equal(nextKeyLabel({ ...pool, next_key_id: "gone" }), null);
  assert.equal(hasUsableKey(pool), true);
  assert.equal(hasUsableKey({ usable_keys: 0 }), false);
  assert.equal(hasUsableKey(null), false);
});

test("the cap form", () => {
  assert.deepEqual(precheckKeyCap(""), { ok: true, value: null });
  assert.deepEqual(precheckKeyCap(" 5 "), { ok: true, value: 5 });
  assert.deepEqual(precheckKeyCap("0.25"), { ok: true, value: 0.25 });
  assert.equal(precheckKeyCap("abc").ok, false);
  assert.equal(precheckKeyCap("0.1").ok, false);
  assert.equal(precheckKeyCap("101").ok, false);
  assert.equal(precheckKeyCap("100").ok, true);
  const low = precheckKeyCap("0.5", 1);
  assert.equal(low.ok, false);
  assert.match(low.ok ? "" : low.message, /at least your per-run cap \(USD 1\.00\)/);
  assert.equal(precheckKeyCap("1", 1).ok, true);
});

test("adding a key: what each failure shows", () => {
  assert.deepEqual(addFailure(403, { type: "/problems/consent-required" }), {
    kind: "consent-required",
    redirect: PROVIDER_KEY_CONSENT_REDIRECT,
  });
  assert.deepEqual(addFailure(401, null), { kind: "signed-out" });
  assert.deepEqual(addFailure(409, { type: "/problems/conflict", reason: "key_limit" }), {
    kind: "form",
    message: KEY_LIMIT_MESSAGE,
    refresh: true,
  });
  assert.deepEqual(addFailure(409, { type: "/problems/conflict", reason: "duplicate_key" }), {
    kind: "field",
    field: "token",
    message: DUPLICATE_KEY_MESSAGE,
  });
  assert.deepEqual(
    addFailure(422, { errors: [{ loc: ["body", "label"], msg: "Too long" }] }),
    { kind: "field", field: "label", message: "Too long" },
  );
  const token = addFailure(422, { errors: [{ loc: ["body", "token"], msg: "Apify said no" }] });
  assert.deepEqual(token, { kind: "field", field: "token", message: "Apify said no" });
  assert.equal(addFailure(422, {}).kind, "field");
  assert.deepEqual(addFailure(503, { type: "/problems/provider-unavailable" }), {
    kind: "form",
    message: PROVIDER_UNAVAILABLE_MESSAGE,
  });
  assert.equal(addFailure(500, null).kind, "form");
});

test("updating and re-checking a key: what each failure shows", () => {
  assert.equal(updateFailure(404, null).kind, "form");
  assert.deepEqual(updateFailure(422, { errors: [{ loc: ["body", "monthly_cap_usd"], msg: "" }] }).kind, "field");
  const cap = updateFailure(422, { errors: [{ loc: ["body", "monthly_cap_usd"], msg: "Too low" }] });
  assert.deepEqual(cap, { kind: "field", field: "cap", message: "Too low" });
  assert.deepEqual(validateFailure(409, { type: "/problems/provider-key-unreadable" }), {
    kind: "form",
    message: KEY_UNREADABLE_MESSAGE,
    refresh: true,
  });
  assert.deepEqual(validateFailure(503, { type: "/problems/provider-unavailable" }), {
    kind: "form",
    message: PROVIDER_UNAVAILABLE_MESSAGE,
  });
  assert.equal(validateResult(key()), "Main key: Apify accepted this key.");
  assert.equal(validateResult(key({ status: "invalid" })), "Main key: Apify did not accept this key.");
});

test("how Apify looks for the Student", () => {
  assert.equal(apifyKeyState(null), "none");
  assert.equal(apifyKeyState({ keys: [], usable_keys: 0 }), "none");
  assert.equal(apifyKeyState({ keys: [key()], usable_keys: 1 }), "connected");
  assert.equal(apifyKeyState({ keys: [key({ enabled: false })], usable_keys: 0 }), "stalled");
});

test("a failed consent read is unknown, never missing", () => {
  assert.equal(consentStateOf({ data: null }), "unknown");
  assert.equal(consentStateOf({}), "unknown");
  assert.equal(consentStateOf({ data: { purposes: [{ purpose: "provider_runs", status: "granted" } as never] } }), "granted");
  assert.equal(consentStateOf({ data: { purposes: [{ purpose: "provider_runs", status: "revoked" } as never] } }), "missing");
  assert.equal(consentStateOf({ data: { purposes: [] } }), "missing");
});

test("a stale list is read again after a 404 or any conflict", () => {
  for (const f of [updateFailure(404, null), updateFailure(409, {}), addFailure(404, null), validateFailure(404, null)]) {
    assert.equal(f.kind, "form");
    assert.equal(f.kind === "form" && f.refresh, true);
  }
  assert.equal(updateFailure(422, {}).kind, "form");
  assert.equal((updateFailure(500, null) as { refresh?: boolean }).refresh, undefined);
});
