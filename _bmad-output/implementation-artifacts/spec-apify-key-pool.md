---
title: 'More than one Apify key per Student: the key pool (v1.0.16, backend)'
type: 'feature'
created: '2026-12-17'
status: 'in-progress'
baseline_commit: '32543bb'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-refresh-incremental.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-personal-sources.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-2-2-add-my-apify-provider-key.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-2-4-see-my-usage-set-spend-caps-and-pause-on-failure.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A Student can connect one Apify key. Apify gives every account a small monthly
credit (about USD 4 on the free plan), and the Student's monthly cap is one number for the whole
account, so a Student with several Apify accounts cannot use all their credit.

**Approach:** A Student keeps up to **5 Apify keys** (each with a label), every one stored,
validated and protected exactly like today's key. Each key has its own monthly cap and its own
month-to-date spend. Every run goes on the first enabled, healthy key whose remaining budget
covers the run's worst case; a key Apify rejects (or whose account is out of credit) is marked
and the same start falls through to the next one. The Student's pooled budget is the sum of what
their usable keys have left. Spend, status and "which key" are shown per key.

## Boundaries & Constraints

**Always:**
- A key is never returned by any endpoint, log or event: the response shows `last4` only (as
  today). Tokens are write-only, `SecretStr`, validated with the existing `validate_token` call
  with no database transaction open, stored with the existing AES-GCM + AAD
  (`provider_credentials:<id>:<owner_id>`).
- Consent is about the provider, not the key: unchanged (`provider_runs`). Revoking it still
  pauses the schedules and refuses every start; the keys are kept.
- The one spend path stays `service.start_provider_run`; key selection and the per-key budget
  check happen inside the existing per-owner advisory lock (`lock_spend("owner:<id>")`), so two
  clicks cannot overspend a key. The per-run cap, the platform cap, the cooldowns and the
  incremental rules are unchanged.
- Forced RLS on every table (no new table is added; `provider_credentials` keeps its RLS),
  `import-linter` (httpx only in `app.adapters`; layers `listings` above `accounts`),
  `check_exposed_schema`, generated client in step with the API.
- The previous web release keeps working during a deploy overlap: `GET/PUT/DELETE
  /provider-key` and `GET/PUT /spend-caps` keep their shapes and act on the **primary key**
  (the one in the lowest slot).

**Never:**
- No secret in a response, log, event, error message or test output. No live Apify spend is
  needed (a fake runner is used); at most USD 0.02 if a live check is ever run.
- A schedule or backfill never starts from a migration outbox.

## Decisions

1. **Storage.** The existing `provider_credentials` table is extended in place (the existing
   ciphertext and AAD stay valid; the existing key becomes key #1 with no re-encryption). New
   columns: `slot` (1..5, unique per owner and provider, so at most 5 and a stable order),
   `label` (at most 40 characters), `enabled`, `status` (`ok`, `invalid`, `exhausted`,
   `not_permitted`, `blocked`) with `exhausted_until`, `monthly_cap_usd` (NULL: use the default
   below), `token_updated_at` (when the secret last changed; `updated_at` moves on any edit).
   The old unique constraint is **recreated under the same name** over `(owner_id, provider,
   slot)`, so the previous release's upsert (slot defaults to 1) still replaces key #1 during an
   overlap. Migration **`0029_apify_key_pool`** (revision id exactly that).
2. **Primary key.** The key in the lowest slot. The old endpoints act on it: `PUT` replaces its
   token (or creates slot 1), `DELETE` removes it, `GET` describes it. A new key takes the lowest
   free slot, so removing slot 1 and adding a key hands it the first position.
3. **Per-key monthly cap.** `monthly_cap_usd` per key, USD 0.25 to 100 (the existing rule),
   and at least the Student's per-run cap. NULL means "the account default": `spend_caps.monthly_usd`
   when the Student set one, else `DEFAULT_MONTHLY_CAP_USD` (USD 4.00). So `PUT /spend-caps`
   keeps its meaning for the old web (with one key it is that key's cap) and is, for the new web,
   "the default monthly cap of a key". The per-run cap stays one number per Student.
4. **Per-key spend.** `provider_runs.key_id` (nullable, `ON DELETE SET NULL`, indexed). Every run
   records the key it was started on; old rows are backfilled to the owner's key #1. A key's
   month-to-date spend, and what it has committed (in-flight runs at their cap, failed runs that
   may have spent at their cap), is the existing `month_spend` rule filtered by `key_id`.
5. **Removed key.** Its runs keep their cost but `key_id` becomes **NULL** (a tombstone would
   keep a reference to a deleted secret row, and it would have to survive account deletion). The
   Student's total month spend still counts them; no key's budget does. Removing the last key
   behaves exactly as having no key does today (`no_key`, schedules paused).
6. **Selection** (`_pick_key`, under the owner's lock; the same code serves the read-only plan):
   keys in slot order; skip a disabled key, a key whose status is not `ok` (an `exhausted` key
   whose `exhausted_until` has passed counts as `ok`), and a key that cannot be decrypted
   (`needs_reentry`); take the first whose `cap - committed - reserved >= the run's worst-case
   charge` (`reserved` is what earlier sources of the same Refresh plan take). No key fits:
   `no_key` (no keys at all), `no_usable_key` (keys exist, none enabled and healthy) or
   `monthly_cap` (usable keys exist, none has the budget). The Refresh plan, which reserves
   sources in order, reserves against the specific key each would pick.
7. **Fallback on a rejected key.** At the start call, a `ProviderKeyInvalid`, or a
   `ProviderRejected` (credit used up, permission, blocked), marks **that key** (`invalid` /
   `exhausted` until the billing-cycle end / `not_permitted` / `blocked`), then, in the same start
   and under the owner's lock, selects the next key that fits (excluding every key already tried
   in this start) and calls Apify again. Each key is tried at most once per start; at most 5
   calls; a fallback is one start (one `provider_runs` row, its `key_id` moves to the key that
   finally ran, one cooldown). When none is left the run fails exactly as today (`key_invalid` or
   `rejected`). A rejection while **polling** a live run marks the run's key but cannot move the
   run to another key (it already exists on that account); it fails as today.
8. **Owner-level pause becomes a roll-up.** `provider_status` stays (old web and `blocks_runs`),
   but it is written only when a failure leaves the Student with **no** usable key. It stands
   (every start is refused `paused` / `exhausted`) unless a key's credit exhaustion has since
   ended, which makes that key usable again and so voids the roll-up. It is cleared by anything
   that can make a key usable (add, replace the token, a successful re-check, enable). The
   migration copies an existing pause onto key #1's status.
9. **Poll and abort use the run's own key** (`provider_runs.key_id`). A run whose key was removed
   (`key_id` NULL) fails as `no_key`, as a deleted key does today, and is never polled with
   another key. A run the previous release starts during a deploy overlap has no `key_id` either,
   so it fails as `no_key` too (counted at its cap): a rare, minutes-long window, accepted.
10. **Duplicates and limits.** A sixth key is refused (409 `key_limit`). A key whose Apify
    account id (`provider_user_id`) equals another of the Student's keys is refused (409
    `duplicate_key`): the credit is per account, so the same account twice adds nothing.
11. **Where the endpoints live.** `/provider-keys` is served by the `listings` module
    (`listings/keys_router.py`) because spend is derived from `provider_runs` (a `listings`
    table) and the module layers forbid `accounts` from importing `listings`. Key rows and every
    secret operation stay in `accounts.service` / `accounts.repo`.
12. **Spend and usage view.** `GET /provider-usage` gains `keys` (per-key spend, cap and status),
    each run's `key_id` / `key_label`, and the pooled `budget_left_usd`. `GET /listings/refresh`'s
    plan names the key each source will use and `budget_left_usd` is pooled.

## API contract

All under `/api/v1`, valid token required (401 otherwise). Errors are RFC 9457 problems
(`application/problem+json`, `type` `/problems/<slug>`). Every endpoint only ever sees the
caller's own keys: another Student's key id is a **404 `not-found`**, never a 403.

Shared type, `ProviderKeyOut`:

```json
{
  "id": "uuid",
  "label": "Main key",
  "slot": 1,
  "last4": "wXyZ",
  "enabled": true,
  "status": "ok",
  "status_until": null,
  "usable": true,
  "is_primary": true,
  "validated_at": "2026-12-17T10:00:00Z",
  "created_at": "2026-12-17T10:00:00Z",
  "monthly_cap_usd": 4.0,
  "monthly_cap_is_default": true,
  "spent_usd": 0.31,
  "committed_usd": 0.36,
  "remaining_usd": 3.64
}
```

- `status`: `ok`, `invalid` (Apify rejected the token), `exhausted` (its account is out of
  credit until `status_until`), `not_permitted`, `blocked`, or `needs_reentry` (stored with a
  retired master key; enter the token again). It is the **effective** status now: an
  `exhausted` key whose end time passed reads `ok`.
- `usable` = `enabled` and `status == "ok"`. `is_primary`: the lowest slot.
- `spent_usd` / `committed_usd` / `remaining_usd`: this UTC month, derived from the key's runs;
  `remaining_usd = max(0, cap - committed)`. `monthly_cap_is_default`: no own cap set.
- `last4` is the only fragment of the token ever shown.

### `GET /provider-keys` (operationId `listProviderKeys`) -> 200 `ProviderKeyPool`

```json
{
  "keys": [ProviderKeyOut, "..."],
  "max_keys": 5,
  "usable_keys": 2,
  "next_key_id": "uuid or null",
  "budget_left_usd": 5.7,
  "monthly_cap_usd": 8.0
}
```

Keys are in slot order. `budget_left_usd` is the pooled budget: the sum of `remaining_usd` over
usable keys. `monthly_cap_usd` is the sum of the caps of the enabled keys (the default cap
when there are no keys). `next_key_id`: the key the next run would use (first usable key whose
remaining budget covers the Student's per-run cap), null when none.

### `POST /provider-keys` (`addProviderKey`) -> 201 `ProviderKeyOut`

Request `{ "token": "string, 8-200 printable ASCII, no spaces, trimmed", "label": "string | null,
at most 40 chars" }`. A missing or blank `label` becomes `Key <slot>`. The label is plain text:
trimmed, inner whitespace collapsed, control characters refused. Apify validates the token
first; then it is stored encrypted. Errors:

| Status | `type` | When |
| --- | --- | --- |
| 403 | `/problems/consent-required` (`purpose: provider_runs`) | no active consent |
| 409 | `/problems/conflict`, `reason: "key_limit"` | already 5 keys |
| 409 | `/problems/conflict`, `reason: "duplicate_key"` | same Apify account as another of my keys |
| 422 | `/problems/validation-error`, `errors[].loc` `["body","token"]` | bad format, or Apify rejected it |
| 422 | same, `["body","label"]` | label too long or has control characters |
| 503 | `/problems/provider-unavailable`, `/problems/credentials-unavailable` | Apify down; no master key |

### `PATCH /provider-keys/{key_id}` (`updateProviderKey`) -> 200 `ProviderKeyOut`

Request, every field optional, at least one required, unknown fields refused (422):
`{ "label": "string", "enabled": true, "monthly_cap_usd": 5.0 }`. `monthly_cap_usd: null`
resets to the default. A cap is 0.25 to 100 and at least my per-run cap (422 on
`["body","monthly_cap_usd"]`). Disabling excludes the key from selection (a run in flight on it
finishes); enabling a healthy key resumes a Student whose only keys were disabled. Errors: 404,
422.

### `DELETE /provider-keys/{key_id}` (`removeProviderKey`) -> 204

404 when the id is not one of my keys (a key already removed included: once it is gone it
cannot be told apart from one that never was mine). The key's runs keep their cost with `key_id`
NULL. Removing the last key pauses my collection schedules, like `DELETE /provider-key`.

### `POST /provider-keys/{key_id}/validate` (`validateProviderKey`) -> 200 `ProviderKeyOut`

Re-checks the stored token with Apify. Accepted: status `ok`, `validated_at` now, clears an
`exhausted` / `invalid` mark. Rejected by Apify: 200 with `status: "invalid"` (a result, not an
error). Errors: 404; 409 `/problems/provider-key-unreadable` (cannot decrypt: replace it);
503 `/problems/provider-unavailable`.

### `PUT /provider-keys/{key_id}/token` (`replaceProviderKeyToken`) -> 200 `ProviderKeyOut`

Request `{ "token": "..." }`. Validates, then replaces the secret in place (same label, slot
and cap; status back to `ok`; `enabled` unchanged). Same 403 / 422 / 503 as add, plus 404 and 409
`duplicate_key`. This is how a `needs_reentry` or `invalid` key is fixed.

### Changed existing endpoints

- `GET/PUT/DELETE /provider-key`: shapes unchanged (`ProviderKeyMeta`); they act on the
  primary key. `has_key` is true when any key exists. `PUT` also enables the key and sets it
  `ok`. `DELETE` removes the primary key only.
- `GET/PUT /spend-caps`: shapes unchanged. `monthly_usd` is now the **default monthly cap of
  a key**.
- `GET /provider-usage`: `month.monthly_cap_usd` is the sum of the enabled keys' caps (the
  default cap with no key), `month.budget_left_usd` (new) the pooled budget, `keys` (new) one
  `ProviderUsageKey` per key:
  `{ id, label, slot, enabled, status, usable, monthly_cap_usd, spent_usd, committed_usd,
  remaining_usd }`, and each run has `key_id` (uuid or null) and `key_label` (string or null:
  null for a removed key, or an Unstop read).
- `GET /listings/refresh` (and the `POST` answer): each `plan.sources[]` gains `key_id` and
  `key_label` (the key it would run on; null when it would not run or is Unstop);
  `plan.usable_keys` (new); `plan.budget_left_usd` is pooled; each `sources[]` line gains
  `key_label` (the key it ran on). New refusal reasons: `no_usable_key` ("none of your keys can
  run right now": all disabled or unhealthy). `monthly_cap` now means no key had the budget.

### Refusal and run `error_kind` additions

`no_usable_key` (refusal). Run failures keep today's `key_invalid`, `rejected`.

</frozen-after-approval>

## Implementation Notes

- Storage: `provider_credentials` extended in place (migration 0029); `provider_runs.key_id`
  (`ON DELETE SET NULL`, indexed, backfilled to key #1). The migration copies a standing
  `provider_status` pause onto key #1; the downgrade carries key #1's failure back to
  `provider_status`, keeps only the primary key per Student and drops the new columns.
- Selection lives in `listings/keypool.py` (pure `Pool.pick`, `Pool.refusal`, pooled budget) and
  is called from `service._check_start` (the old `_refusal` is a wrapper), under the owner's spend
  lock; the Refresh plan passes `reserved` per key so each source is checked against the key it
  would really pick.
- Fallback is `service._next_key`: in one transaction under the owner's lock it marks the failed
  key (`accounts.record_key_failure`), re-picks excluding every key tried in this start and moves
  `provider_runs.key_id`. Polling and aborts decrypt the run's own key (`accounts.decrypt_key`).
- `provider_status` is a roll-up written only when no key is usable and ignored while one is.
- `/provider-keys` is served by `listings/keys_router.py` (spend is a listings table; the layers
  forbid accounts importing listings). Operation ids: `listProviderKeys`, `addProviderKey`,
  `updateProviderKey`, `removeProviderKey` (the old `deleteProviderKey` stays on `/provider-key`),
  `validateProviderKey`, `replaceProviderKeyToken`.
- Tests: `RunsDb.execute` attaches a hand-written `provider_runs` insert to the owner's first key
  (a run row stands for a run a key paid for); the fake runner gained per-token errors, accounts
  and rejections.

## Spec Change Log

- 2026-12-17: Spec written with the API contract; endpoints stubbed so the web can compile
  against the generated client.
- 2026-12-17: `DELETE /provider-keys/{id}` of a key that is gone is a 404, not an idempotent 204
  (a removed key cannot be told apart from one that was never the caller's). Contract otherwise
  as pushed.

## Verification

- API: `tests/test_key_pool.py` (29 pure tests: selection order, budgets, reservation per key,
  refusal reasons, label and cap rules, no token field) and `tests/test_key_pool_db.py` (DB, CI
  only: the endpoints and their errors, user isolation, selection, per-key caps, fallback on
  `key_invalid` / credit / permission / blocked with each key tried once, replaced-token guard,
  polling with the run's own key, removed key, two clicks at once, usage and plan figures, the
  previous release's endpoints, constraints, forced RLS, account deletion, migration 0029 with
  data and its downgrade). Older tests adapted where the contract moved (isolation registry, the
  usage run fields, the exhausted-credit resume now also moves the key's own end time, the
  fake runner's per-token behaviour, hand-written run rows attached to the owner's first key).
  `uv run lint-imports`: 9 kept, 0 broken. No DB locally, so DB tests run in CI.
- Client: `npm run gen:api` regenerated and committed.
- No live Apify use.

Risks and left out
- DB tests run in CI only.
- Reordering keys is not offered (order is the slot).
