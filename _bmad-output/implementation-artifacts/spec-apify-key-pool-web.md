---
title: 'More than one Apify key per Student: the web UI (v1.0.16)'
type: 'feature'
created: '2026-12-17'
status: 'in-review'
baseline_commit: '32543bb'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-apify-key-pool.md'
---

## Scope

Web only; the API contract is in `spec-apify-key-pool.md` (generated client `web/src/api`).

## What the UI does

- **Settings > Apify connection** (`/settings/provider-key`): "Your Apify keys" card. No key: "No token
  saved yet." and the add form (consent first, as before). Keys: a pooled summary ("2 of 3 keys can run
  - USD 5.70 left of USD 8.00 this month - Next run uses <label>"), then one row per key (slot order):
  label, "Used next" badge (only with more than one key), masked `last4`, status badges (Valid, Invalid,
  Out of credit, Not permitted, Blocked, Re-enter token, plus Disabled), a one-line explanation for an
  unhealthy key, this month's spend against the key's cap with a meter, and the actions Rename, Disable or
  Enable, Re-check, Cap, Replace token, Remove (with a confirm dialog). A blank cap resets to the default.
- **Add a key**: label (optional) plus token (password input, cleared after sending, never echoed or kept).
  With keys already added the form opens from "Add another key"; at the limit a line says so. API errors
  are shown where they belong: duplicate account and bad token on the token field, a long label on the
  label field, key limit and Apify unavailable on the form, consent required redirects to the consent page.
  Note under the form: "Use only Apify accounts you own, and keep to Apify's terms."
- **Usage and spend caps**: with more than one key the month line is pooled ("across your keys, of USD 8.00
  in caps - USD 7.90 left in total"), the cap field is labelled "Default monthly cap per key", and the runs
  table gets a Key column (`key_label`). New refusal `no_usable_key` has plain-language copy.
- **Refresh plan line** (feed Refresh button): with `usable_keys` > 1 each source names the key it starts on
  and the budget reads "left across your keys". One key reads as before. `no_usable_key` is a block message
  linking to the keys page.
- **Dashboard setup checklist and tour**: "Apify connected" now means a usable key in the pool
  (`GET /provider-keys` -> `usable_keys > 0`), not just that the primary key is healthy.
- Onboarding step 5 and the landing/feed banner are unchanged: they use the same manager (`onKeyState` is
  now "any key saved") and `GET /provider-key` (has_key is true when any key exists).
- Accessibility: every input labelled, action buttons carry the key's label in their accessible name, a
  persistent `role="status"` region announces add, change and removal, errors are `role="alert"`, the editors
  focus their field, rows wrap on a phone.

## Code map

- `web/src/lib/provider-keys.ts` (+ test): label rules, limit, badges, details, spend lines, pooled summary,
  cap check, failure mapping for add, update and re-check.
- `web/src/lib/provider-usage.ts`, `refresh.ts`: pooled month line, run key, plan text, `no_usable_key`.
- `web/src/components/provider-key/`: `provider-key-manager.tsx` (loads the pool, runs one change at a time,
  re-reads after each), `provider-key-row.tsx`, `provider-key-add-form.tsx`.
- e2e: `web/e2e/provider-keys.spec.ts` (read-only, with a guard that aborts any non-GET to
  `/api/v1/provider-key*`), plus the mobile overflow list in `settings.spec.ts`.

## Contract notes for the API

- Problem bodies are read as `type` and `reason` at the top level (`/problems/conflict` + `key_limit` or
  `duplicate_key`), `errors[].loc` containing `label`, `token` or `monthly_cap_usd`.
- `GET /provider-keys` is used by the manager, the dashboard checklist and the tour (until it is deployed
  it answers 501 in the stub, so these three show "couldn't check"/not connected).
- Gap, minor: the pool has no per-run cap, so the web cannot pre-check "cap at least the per-run cap" and
  relies on the API's 422 on `monthly_cap_usd` (its message is shown). `GET /provider-usage` carries `caps`
  if a later change wants the floor.
- Gap, minor: `ProviderKeyOut.validated_at` is shown nowhere (spec says nothing about its use); it is left out.

## Patch round 1 (review of PR #46)

- Keys, consent status and the per-run cap are read independently: a failed consent read keeps the list
  and shows a small "could not check consent" line (with Try again) in place of the add form.
- A 404, a `key_in_use` 409 (copy: "This key has a run in progress. Try again when it finishes.") or any
  other 409 shows its message and reads the list again, so a stale row goes away. An unknown 409 reads
  "Your keys changed meanwhile".
- The per-run cap comes from `GET /spend-caps` (the pool response has none) and is the floor of the cap
  check in the UI.
- Pooled figures say "across your keys"; a per-key figure says "left on this key"; a short note under the
  summary says one run uses one key at a time.
- The change logic is in `web/src/lib/key-changes.ts` (one change at a time, where each error shows, the
  consent redirect, when to read the list again), tested with a fake client in `key-changes.test.ts`.
- A Student whose keys all are off, invalid or out of credit sees "All your keys are off or out of credit.
  Open Apify connection." on the dashboard checklist and a matching last tour step.
- e2e: both new specs abort any non-GET to `**/api/v1/**`. The API of this release (key pool, Indeed in
  the source list) must be deployed before the e2e is run.

## Verification

- `npm run lint`, `npm run typecheck`, `npm test` (351 pass), `npm run e2e:typecheck` and `npm run build`.
- The e2e is read-only and was not run against a live account.
- No test mutates a real account: the mutation tests use a fake client.
