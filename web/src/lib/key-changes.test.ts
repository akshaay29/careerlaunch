// Run with `npm test` (node --test with TypeScript type stripping). A fake client stands in for
// the generated SDK: nothing here can touch a real account.
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  BUSY_MESSAGE,
  ChangeGuard,
  NETWORK_MESSAGE,
  addFormError,
  followUp,
  outcomeOf,
  outcomeOfNoContent,
  rowMessage,
  type ApiResult,
} from "./key-changes.ts";
import {
  DUPLICATE_KEY_MESSAGE,
  KEY_CONFLICT_MESSAGE,
  KEY_IN_USE_MESSAGE,
  KEY_LIMIT_MESSAGE,
  KEY_NOT_FOUND_MESSAGE,
  addFailure,
  updateFailure,
} from "./provider-keys.ts";
import { PROVIDER_KEY_CONSENT_REDIRECT } from "./provider-key.ts";

type Key = { label: string };
const ok = (label: string): ApiResult<Key> => ({ data: { label }, response: { status: 200 } });
const fail = (status: number, error: unknown = {}): ApiResult<Key> => ({ error, response: { status } });

test("a change that worked says so and asks for the list to be read again", async () => {
  const guard = new ChangeGuard();
  const settled = await guard.run(async () =>
    outcomeOf(ok("Main"), (k) => `Renamed to ${k.label}.`, updateFailure),
  );
  assert.deepEqual(settled, { kind: "done", notice: "Renamed to Main." });
  assert.deepEqual(followUp(settled), { reload: true, notice: "Renamed to Main.", signedOut: false, redirect: null });
  assert.equal(rowMessage(settled), null);
  assert.equal(addFormError(settled), null);
  assert.equal(guard.isBusy, false);
});

test("one change at a time: a second one is not started", async () => {
  const guard = new ChangeGuard();
  let release: () => void = () => {};
  const gate = new Promise<void>((resolve) => (release = resolve));
  const calls: string[] = [];
  const first = guard.run(async () => {
    calls.push("first");
    await gate;
    return { ok: true, notice: "first" };
  });
  assert.equal(guard.isBusy, true);
  const second = await guard.run(async () => {
    calls.push("second");
    return { ok: true, notice: "second" };
  });
  assert.deepEqual(second, { kind: "busy" });
  assert.deepEqual(rowMessage(second), { message: BUSY_MESSAGE });
  assert.equal(followUp(second).reload, false);
  release();
  assert.deepEqual(await first, { kind: "done", notice: "first" });
  assert.deepEqual(calls, ["first"]);
  // free again afterwards
  assert.equal((await guard.run(async () => ({ ok: true, notice: "third" }))).kind, "done");
});

test("busy is reported to the page while a change runs", async () => {
  const guard = new ChangeGuard();
  const seen: boolean[] = [];
  await guard.run(async () => ({ ok: true, notice: "x" }), (b) => seen.push(b));
  assert.deepEqual(seen, [true, false]);
});

test("a network error is a message in the row, and frees the guard", async () => {
  const guard = new ChangeGuard();
  const settled = await guard.run(async () => {
    throw new Error("offline");
  });
  assert.deepEqual(settled, { kind: "network" });
  assert.deepEqual(rowMessage(settled), { message: NETWORK_MESSAGE });
  assert.equal(followUp(settled).reload, false);
  assert.equal(guard.isBusy, false);
});

test("add: errors land on the token field, the label field or the form", async () => {
  const guard = new ChangeGuard();
  const add = (result: ApiResult<Key>) =>
    guard.run(async () => outcomeOf(result, (k) => `${k.label} added`, addFailure));

  const duplicate = await add(fail(409, { reason: "duplicate_key" }));
  assert.deepEqual(addFormError(duplicate), { field: "token", message: DUPLICATE_KEY_MESSAGE });

  const limit = await add(fail(409, { reason: "key_limit" }));
  assert.deepEqual(addFormError(limit), { field: null, message: KEY_LIMIT_MESSAGE });
  assert.equal(followUp(limit).reload, true); // the list was stale: read again

  const label = await add(fail(422, { errors: [{ loc: ["body", "label"], msg: "Too long" }] }));
  assert.deepEqual(addFormError(label), { field: "label", message: "Too long" });
  assert.equal(followUp(label).reload, false);

  const token = await add(fail(422, { errors: [{ loc: ["body", "token"], msg: "Nope" }] }));
  assert.deepEqual(addFormError(token), { field: "token", message: "Nope" });
});

test("a withdrawn consent sends the Student to the consent page, with no message", async () => {
  const guard = new ChangeGuard();
  const settled = await guard.run(async () =>
    outcomeOf(fail(403, { type: "/problems/consent-required" }), () => "", addFailure),
  );
  assert.deepEqual(settled, { kind: "consent", redirect: PROVIDER_KEY_CONSENT_REDIRECT });
  assert.equal(addFormError(settled), null);
  assert.deepEqual(followUp(settled), { reload: false, notice: null, signedOut: false, redirect: PROVIDER_KEY_CONSENT_REDIRECT });
});

test("a session that ended signs out, with no message", async () => {
  const guard = new ChangeGuard();
  const settled = await guard.run(async () => outcomeOf(fail(401), () => "", updateFailure));
  assert.deepEqual(settled, { kind: "signed-out" });
  assert.equal(followUp(settled).signedOut, true);
  assert.equal(rowMessage(settled), null);
});

test("remove: 204 is done; a 404 keeps its message and reads the list again", async () => {
  const guard = new ChangeGuard();
  const done = await guard.run(async () =>
    outcomeOfNoContent({ response: { status: 204 } }, "Main was removed.", updateFailure),
  );
  assert.deepEqual(done, { kind: "done", notice: "Main was removed." });

  const gone = await guard.run(async () =>
    outcomeOfNoContent({ response: { status: 404 } }, "x", updateFailure),
  );
  assert.deepEqual(rowMessage(gone), { message: KEY_NOT_FOUND_MESSAGE });
  assert.equal(followUp(gone).reload, true);
  assert.equal(followUp(gone).notice, null);
});

test("remove while a run is in flight: plain words, and the list is read again", async () => {
  const guard = new ChangeGuard();
  const settled = await guard.run(async () =>
    outcomeOfNoContent({ response: { status: 409 }, error: { reason: "key_in_use" } }, "x", updateFailure),
  );
  assert.deepEqual(rowMessage(settled), { message: KEY_IN_USE_MESSAGE });
  assert.equal(KEY_IN_USE_MESSAGE, "This key has a run in progress. Try again when it finishes.");
  assert.equal(followUp(settled).reload, true);
});

test("an unknown 409 is handled calmly on every action", async () => {
  const guard = new ChangeGuard();
  for (const fn of [updateFailure, addFailure]) {
    const settled = await guard.run(async () =>
      outcomeOf(fail(409, { reason: "something_new" }), () => "", fn),
    );
    assert.deepEqual(rowMessage(settled), { message: KEY_CONFLICT_MESSAGE });
    assert.equal(followUp(settled).reload, true);
  }
  // even with no body at all
  const bare = await guard.run(async () => outcomeOf(fail(409, null), () => "", updateFailure));
  assert.deepEqual(rowMessage(bare), { message: KEY_CONFLICT_MESSAGE });
});

test("a cap error is shown in the row", async () => {
  const guard = new ChangeGuard();
  const settled = await guard.run(async () =>
    outcomeOf(
      fail(422, { errors: [{ loc: ["body", "monthly_cap_usd"], msg: "Too low" }] }),
      () => "",
      updateFailure,
    ),
  );
  assert.deepEqual(rowMessage(settled), { message: "Too low" });
  assert.equal(followUp(settled).reload, false);
});
