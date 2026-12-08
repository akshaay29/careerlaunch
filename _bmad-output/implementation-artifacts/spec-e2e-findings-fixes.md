---
title: 'E2E browser findings fixes'
type: 'bugfix'
created: '2026-12-09'
status: 'in-review'
baseline_commit: 'b1229bf'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/test-reports/e2e-browser-2026-12-09.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The live-site Playwright run of 2026-12-09 found three problems: (1) on a phone the Tracker board makes the whole page wider than the screen (document 1731 px on a 412 px screen); (2) "Listings below your threshold" showed 200 on the feed and 500 on the dashboard in the same session; (3) a job added with "Add external job" leaves a manual Listing behind that the Student cannot delete, and e2e runs leave such Listings in the owner's account.

**Approach:** Small targeted fixes in the web board layout, the feed count contract, and a manual-Listing delete path in the API (tracker module) with a web action, client regeneration, tests, and an e2e teardown that cleans up through the new endpoint.

## Boundaries & Constraints

**Always:**

1. **Board width.** On `/tracker?view=board` the document is exactly as wide as the viewport; only the column strip scrolls sideways (its own `overflow-x-auto` with snap). Other pages unchanged.
2. **Below-threshold count.** The feed notice and the dashboard Top matches card show the same number for the same filters: the count of visible, unexpired, scored Listings below the threshold, never bounded by the page size. When the API can only know a lower bound (a provisional feed that scored a capped candidate set), it says so (`hidden_below_threshold_capped`) and the web shows "N+". A filtered feed says the count is for its filters.
3. **Manual Listing delete.** Only the caller's own `manual` Listing can be deleted; any other id (pool, someone else's, unknown) is a 404 problem that leaks nothing. A manual Listing and its Application are one job: deleting either deletes both, in one transaction (Application history cascades, `ApplicationClosed` published as for an Application delete, scores cascade). An explicit cleanup deletes the caller's manual Listings that no Application references.
4. Module order (AD-20) and AD-2 hold: the endpoints live in `tracker` (which may call `listings.service`); `listings` never reads the Tracker's table. No new table, no migration; RLS and account deletion unaffected (manual Listings already cascade with the account; purge of an expired manual Listing still SET NULLs its Application).
5. The e2e teardown deletes only manual Listings whose title starts with `E2E test job`, one by one, through the new endpoint.

**Never:** delete a pool Listing or another Student's Listing; change scoring; touch prod data from tests.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected |
|---|---|---|
| Phone board | 412 px viewport, 6 columns | `scrollWidth == innerWidth == 412`; strip scrolls inside |
| Count vs page size | 230 stored scores below threshold | `hidden_below_threshold_count` 230 for limit 1, 5, 20, 50 |
| Provisional, capped | candidates ≥ `FEED_ON_REQUEST_CAP` | count of the scored set, `capped` true, web "N+" |
| Provisional, under cap | fewer candidates than the cap | exact count, `capped` false |
| Delete own manual Listing, tracked | `DELETE /listings/{id}` | 204; Listing, Application, history, scores gone |
| Delete own manual Listing, orphan | same | 204; Listing gone |
| Pool / other Student's / unknown | same | 404 problem, nothing changes |
| Cleanup | `DELETE /listings/manual/unused` | 200 `{deleted: n}`; only caller's untracked manual Listings |

</frozen-after-approval>

## Code Map

- `web/src/components/tracker/tracker-board.tsx`, `web/src/lib/board.ts` (+ test), `web/src/components/provider-key/provider-usage.tsx`.
- `api/app/modules/matching/{service,schemas,router}.py`, `api/tests/test_feed.py`; `web/src/lib/{feed,dashboard}.ts` (+ tests), `web/src/components/feed/feed-view.tsx`, `web/src/components/dashboard/top-matches-card.tsx`, `web/e2e/feed.spec.ts`.
- `api/app/modules/tracker/{service,router,schemas}.py`, `api/app/modules/listings/{service,repo}.py`, `api/tests/{test_manual_listings,test_isolation}.py`; `web/src/components/listings/listing-detail.tsx`, `web/src/components/tracker/application-view.tsx`, `web/src/lib/{tracker,manual-listing}.ts` (+ tests), `web/src/api/*` (generated), `web/e2e/global-teardown.ts`, `web/e2e/support/throwaway.ts`.

## Tasks & Acceptance

**Execution:**
- [x] Fix 1: board strip is the containing block of its `sr-only` text; static test.
- [x] Fix 2: `hidden_below_threshold_capped`; API tests (count independent of limit, capped/exact provisional); shared web display helper used by feed and dashboard; tests.
- [x] Fix 3: `DELETE /api/v1/listings/{listing_id}` and `DELETE /api/v1/listings/manual/unused`; tests (ownership, 404s, cascade both ways, cleanup, isolation registry/write routes); web Delete on a manual Listing's detail page and wording on the Application delete; client regenerated; e2e teardown.

**Acceptance Criteria:**
- Given the API suite for matching/feed/listings/tracker/isolation/auth/health, import-linter and the exposed-schema check, and the web gen:api, lint, typecheck, test and build, when they run, then everything passes.
- Given the deployed site, when the e2e test "the board page does not overflow the phone screen sideways @mobile" runs, then it passes (to be rerun by the owner after deploy).

## Implementation Notes

- **Fix 1 root cause.** Every board column header holds an `sr-only` count label ("Applications"), and a final card an `sr-only` sentence. `sr-only` is `position: absolute`. The strip (`overflow-x-auto`) was not positioned, so those elements' containing block was outside it: its overflow did not clip them, and they stretched the document's scrollable overflow to the strip's full width (the last column's label sits at ~1731 px). Chrome then widened the layout viewport (`innerWidth` 1648). Fix: the strip is `relative` (plus `min-w-0`, `overscroll-x-contain`), its classes live in `BOARD_SCROLLER_CLASS` with a unit test; the loading skeleton and the provider-usage table scroller got `relative` too. Verified by reasoning and the static test only (the e2e needs a signed-in session; rerun against prod after deploy).
- **Fix 2 root cause.** No count is bounded by `limit`: the `ready` count is one `COUNT(*)` over every stored score (now proven by a test with limits 1–50). The two numbers came from the two count sources of the same endpoint: a `provisional` feed counts only the candidates it scored on request (at most `FEED_ON_REQUEST_CAP`), while a `ready` feed counts the stored scores (at most `MATCH_CANDIDATE_CAP` = 500 pool candidates plus manual ones). The feed opened while scores were not stored yet (or with a filter) and the dashboard after the priority recompute had stored them; both were shown as exact. The "10 × limit" pattern in the report was a guess from one probe. Decision: the provisional count is reported as a lower bound (`hidden_below_threshold_capped`; refined in the review fixes below: true only when the cap left pool Listings out and the count is above 0) and both pages render it as "N+" through one helper (`belowThresholdCount`). The `ready` count stays exact for what the feed can show (unscored pool Listings are never in the feed). A filtered feed's notice says "matching your filters" so a smaller filtered number is not mistaken for a disagreement.
- **Fix 3 design.** A manual Listing exists only for its Application, so they are deleted together from either side: `DELETE /applications/{id}` already deleted the caller's manual Listing; the new `DELETE /listings/{listing_id}` (served by the tracker router, which sees both tables) deletes the Application first through the same `delete_application` path (ApplicationClosed, unpin, history) and then the Listing, else just the Listing. 404 for anything that is not the caller's own manual Listing. `DELETE /listings/manual/unused` deletes the caller's manual Listings with `pin_count = 0` that no Application of theirs references (checked against the Tracker too), under the manual-add advisory lock, and returns `{deleted}`. A Listing an add creates concurrently is uncommitted (invisible) or already pinned. Account deletion and the purge job are unchanged (the Listing rows still cascade with the account; a purged manual Listing still SET NULLs its Application). No new table, so RLS is unchanged.
- **Web.** A manual Listing's detail page (only its owner can open it) has a Delete action with a confirmation; when it is tracked the text says its Application and history go too. The Application delete text for a job added by the Student says the job entry goes too.
- **Review fixes (round 1).**
  - *Delete vs Save race.* A save from another tab could commit between `delete_manual_listing`'s Application lookup and its Listing delete, leaving an Application with `listing_id` NULL. Now: the Student's manual-add advisory lock is taken first (a delete and an add / re-add of the same link serialise); an untracked Listing is deleted with one `DELETE … AND pin_count = 0 RETURNING id` (a save that pinned it first makes the DELETE wait, then match nothing: Postgres re-checks the WHERE on the committed row); when nothing was deleted and it is still the caller's manual Listing, the Application is re-read and deleted through `delete_application` (lock order Application, then Listing; the Listing is never locked first, and a DELETE that matches nothing takes no lock). An Application deleted meanwhile maps to the documented "No such Listing." 404. The unused `lock` parameter of `is_own_manual` was removed. Tests drive both interleavings with two sessions (waiting until one backend is blocked on a lock), plus the pinned fallback with a stubbed first lookup, and that a tracked open delete publishes `ApplicationClosed` in the transaction (a closed one publishes nothing).
  - *Capped flag.* `reached the cap` gave false positives (a pool exactly at the cap; a few pool Listings plus manual ones, which come on top of the cap). The candidate query now reads `cap + 1` pool rows (the oldest is dropped before scoring) and `hidden_below_threshold_capped` is true only when more than the cap of pool Listings passed the filters **and** the hidden count is above 0 (decision: a 0 count shows no notice, so "0+" is never reported). Recompute's `candidate_set` is unchanged (it ignores the flag). Boundary tests: pool = cap, cap + 1, 1 pool + 3 manual, cap + 1 with 3 manual, and over the cap with nothing hidden.
  - *My manual Listings.* `GET /api/v1/listings/manual?include_expired=&limit=&cursor=` (listings router, declared before `/listings/{listing_id}`) pages the caller's own manual Listings newest first with `source` ("manual"), `expired` and `tracked` (an Application pins it; the pin is the listings-side view, AD-2). Isolation list-route checks cover it (B sees nothing of A's, A sees theirs).
  - *Web.* The detail page's Save tells the page (`onChange`), so Delete's wording follows; a failed saved-state lookup is its own state (Save shown, Delete with the cautious "if it is in your Tracker…" text). Delete handles 401 (log in again) and toasts "Job deleted." / "Job and its Application deleted." before going to the Tracker. Expired orphans: a new Settings page "Jobs you added" (`/settings/added-jobs`, a hub card; chosen over the Tracker footer as the least intrusive place) lists untracked manual Listings, expired too, each with a confirmed Delete, and "Remove all unused" (confirmed) calling `DELETE /listings/manual/unused`.
  - *E2E teardown.* Leftovers are found through the owner's manual list (expired included), with the strict filter kept (source manual, company "E2E Test Co", title prefix "E2E test job"), deleted one by one.
  - *Board overflow test.* Every sideways scroller (board strip, its skeleton, provider-usage table) renders `<ScrollStrip>`, whose classes come from `scrollStripClass` (`relative min-w-0` + `overflow-x-auto` or clipped). Unit test on the classes, plus a static source check that those modules import and use `ScrollStrip` and hand-roll no `overflow-x-*` scroller; `BOARD_SCROLLER_CLASS` now holds layout only and may not undo the positioning.

## Spec Change Log

## Review Triage Log

## Verification

**Commands:**
- `cd api && uv run pytest tests/test_feed.py tests/test_manual_listings.py tests/test_isolation.py ... -q` -- expected: all pass
- `cd api && uv run lint-imports && uv run python scripts/check_exposed_schema.py` -- expected: clean
- `cd web && npm run gen:api && npm run lint && npm run typecheck && npm test && npm run build` -- expected: clean
