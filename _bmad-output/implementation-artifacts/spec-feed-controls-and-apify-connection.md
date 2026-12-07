---
title: 'Feed controls and Apify connection discoverability'
type: 'feature'
created: '2026-12-07'
status: 'in-progress'
baseline_commit: 'bc74aabb4186a9b0a458369476b2bef4094a07d2'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-3-3-my-ranked-feed.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-ui-redesign.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A real Student opened the feed and saw nothing.
- Their threshold was 81 and their best score 66, so every Listing was hidden behind a checkbox they didn't notice.
- The feed has no way to adjust the threshold, filter or sort in place.
- The Apify key page ("Provider Key") is only reachable through a jargon-titled Settings card, so they couldn't find where to add it.

**Approach:**
- Make the feed live and adjustable: a threshold slider that saves to Preferences, a visible count of hidden Listings, server-side filters and sort, and inline Save/Apply.
- Rename "Provider Key" to "Apify connection" across the UI and surface it in onboarding, on the feed and on the landing page.

## Boundaries & Constraints

**Always:**
- **Feed API** (`GET /api/v1/feed`) gains optional query params. They apply to both `ready` and `provisional` feeds, and invalid values give 422 problem+json.
  - `job_type`: `internship` | `full_time`; repeatable, any-of. NULL job type matches only when no filter is given.
  - `location`: a case-insensitive substring of the Listing location, 1–100 characters.
  - `remote`: boolean. When true, only Listings whose location or title contains "remote" or "work from home" (case-insensitive) match. This is a heuristic, documented as such; a proper workplace field comes in a later story.
  - `sort`: `score` (default; the existing order) | `newest` (`posted_at DESC NULLS LAST, first_seen_at DESC, id DESC`). The keyset cursor must encode the sort, and a cursor from one sort is rejected for the other (422).
  - The response gains `hidden_below_threshold_count: int`. It counts matching visible, unexpired Listings below the threshold when the toggle is off (0 when on), computed in one extra indexed query for `ready` and from the scored set for `provisional`. The existing `hidden_below_threshold` boolean stays (it equals count > 0).
  - The cursor still works across all of these; tests cover each param and combinations.
- **Threshold slider on the feed:**
  - a 0–100 slider (step 5) showing the current threshold;
  - on release it PUTs the full Preferences body with the new threshold through the existing endpoint, then refetches the feed;
  - optimistic UI with a revert and an error toast on failure;
  - keyboard accessible, with a label.
- **Hidden notice:** when the count is above 0, show a visible notice, "{n} Listings are below your threshold of {t}." with buttons "Show them" (sets the toggle) and "Lower threshold" (focuses the slider). Replace the easy-to-miss checkbox with a clearly styled switch.
- **Filter bar:** job type chips, a Remote switch, a location input (debounced 400 ms) and a sort select. State lives in URL params (`type`, `remote`, `loc`, `sort`, `below`); changing it refetches without a full page reload; there is a "Clear filters" action.
- **Inline actions on cards:** Save / "Saved · Open" (existing component), Apply (external, existing `safeExternalUrl`), and "Why this score". Saving shows a success toast. Add a minimal toast system (Radix Toast from the existing `radix-ui` package, or a small accessible custom one with `aria-live="polite"`), mounted once in the root layout.
- **Apify connection:**
  - **Naming:** every user-facing "Provider Key" becomes "Apify connection"; page title "Connect Apify". Routes and API names stay.
  - **Onboarding:** an optional step "Connect Apify (optional)" after Preferences. It shows the setup steps and the existing key form (reuse `ProviderKeyManager`), plus a "Skip for now" button. The step indicator includes it.
  - **Feed banner:** when the Student has no key, show "Connect Apify to collect fresh jobs matched to your preferences," linking to `/settings/provider-key`. It can be dismissed per session (sessionStorage) and is never shown when a key exists.
  - **Landing page:** the "Bring your own Apify key" card links to `/signup` (signed out) or `/settings/provider-key` (signed in).
  - **Settings hub:** the card is titled "Apify connection", with the description "Collect fresh LinkedIn jobs with your own Apify account".
- **Preferences defaults:** when a Student first opens Preferences with no row, the form pre-fills `threshold` with 50 (not 60) and locations with `India`. Only the initial form values change; existing rows are untouched and the API default is unchanged. The form shows a hint under the threshold: "Most matches score between 30 and 70."
- Keep all existing behaviour, strings that tests assert, security rules (plain text, `safeExternalUrl`, rel) and accessibility (labels, focus, aria-live).

**Never:**
- Changing scoring or the recompute rules.
- Collection or "Refresh now" (next story).
- A dashboard or kanban (later story).
- A new workplace DB column (later story).
- New dependencies beyond pinned shadcn-standard ones.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|---|---|---|---|
| All below threshold | threshold 81, max score 66, 200 scored | items empty; `hidden_below_threshold_count` 200; notice "200 Listings are below your threshold of 81." | N/A |
| Slider | drag to 50 | Preferences saved with threshold 50; feed refetched; items shown | save fails: revert and error toast |
| Job type filter | `job_type=internship` | only internships | `job_type=x`: 422 |
| Remote | `remote=true` | only Listings whose location or title mentions remote / work from home | N/A |
| Location | `location=bengaluru` | substring match, case-insensitive | over 100 characters: 422 |
| Sort newest | `sort=newest` | newest first; paging stable | cursor from `sort=score` used with newest: 422 |
| Provisional + filters | no stored scores | filters and sort applied to the scored set | N/A |
| Count with toggle on | `show_below_threshold=true` | count 0, below items included | N/A |
| No key | Student without a key | feed banner shown, dismissible | N/A |
| Has key | key saved | no banner | N/A |
| Onboarding | finishes Preferences | "Connect Apify (optional)" step; Skip goes to done | N/A |
| Save on card | click Save | Saved · Open plus a success toast | API error: error toast |
| URL state | `/feed?type=internship&remote=1&sort=newest` | controls reflect the URL; reload keeps them | N/A |

</frozen-after-approval>

## Code Map

- `api/app/modules/matching/{router,service,repo,schemas}.py` -- the `getFeed` route, `feed()`, `feed_page`, the provisional path, the cursor encode/decode; add params, count and sort. Tests: `api/tests/test_feed.py` (extend).
- `web/src/components/feed/feed-view.tsx`, `web/src/app/feed/page.tsx`, `web/src/lib/feed.ts` (+ tests) -- controls, URL state, notice, banner; `web/src/components/listings/listing-card.tsx`, `web/src/components/tracker/save-listing-button.tsx`.
- `web/src/components/preferences/preferences-editor.tsx` -- defaults and hint; the threshold field; the Preferences API body shape (all fields required).
- `web/src/app/onboarding/page.tsx`, `web/src/components/consent/onboarding-consent-step.tsx` -- the step flow and indicator.
- `web/src/components/provider-key/*`, `web/src/app/settings/provider-key/page.tsx`, `web/src/app/settings/page.tsx`, `web/src/app/page.tsx` -- renames and links.
- `web/src/app/layout.tsx` -- the toast provider. Regenerate the client (`npm run gen:api`) after the API change.

## Tasks & Acceptance

**Execution:**
- [x] API: feed params, count, sort and cursor, with tests.
- [x] Web: feed controls, notice, banner, toasts, inline actions; Apify connection renames, onboarding step, landing link; Preferences defaults; helper tests.

**Acceptance Criteria:**
- Given a Student with threshold 81 and best score 66, when they open the feed, then they see "200 Listings are below your threshold of 81." and can reveal them or lower the threshold with the slider in one action.
- Given the full API suite, import-linter, the schema check, and the web lint, typecheck, test and build, when they run, then all pass.

## Implementation Notes

- **API filters** (`matching.repo.FeedFilters`, `_filtered`): `job_type IN (...)` (so NULL never matches a filter), `location ILIKE '%…%'` with `%`, `_` and `\` escaped, and `remote` as an OR of ILIKEs over location and title for "remote" / "work from home". The provisional path applies the same rules in Python (`service.matches_filters`, `casefold`) to the visible scored set.
- **Sort and cursor:** `newest` orders by `coalesce(posted_at, '-infinity') DESC, first_seen_at DESC, id DESC`, keyset over those three. A `newest` cursor is `new|posted|first_seen|id` (the `score` cursor is unchanged, `score|…`), so a cursor of one sort fails to decode under the other (422).
- **Count:** `repo.count_below` is one `count(*)` over the same join, guard and filters with `score < threshold` (ready); provisional counts the visible, filtered scored set. `has_scores(below=)` is gone; `hidden_below_threshold` is now `count > 0`. Setup-needed reports 0. The ready/provisional decision still ignores filters (a filtered-empty ready feed stays `ready`).
- **Web feed:** `/feed` reads `type` (repeatable), `remote=1`, `loc`, `sort=newest`, `below=1` (`lib/feed.ts` `controlsFromParams`/`feedSearch`/`feedQuery`); controls change the URL with `router.replace(..., { scroll: false })` and `FeedView` refetches page 1 while the previous results stay on screen (dimmed, `aria-busy`). The slider is Radix Slider (step 5, `onValueCommit` = release or key press), it GETs Preferences and PUTs `payloadFrom(prefs, { threshold })`; success toasts and refetches, failure reverts and shows an error toast. "Lower threshold" focuses the slider thumb. The checkbox became a Radix Switch (same `feed-below-toggle` test id and label). A filtered empty feed says "No Listings match these filters."; the hidden notice reads "1 Listing is below…" for one.
- **Toasts:** `components/ui/toast.tsx` (Radix Toast, mounted by the root layout; `useToast()` is a no-op outside it). Save shows "Saved to your Tracker." or the error as a toast (the inline error stays).
- **Apify:** setup steps extracted to `ProviderKeySteps`; `ProviderKeyManager` gained `onKeyState(hasKey)` so onboarding's step shows "Skip for now" or, once a key is saved, "Continue". The Preferences step's button is now "Save and continue". Without `provider_runs` consent the manager links to the consent page (which returns to `/settings/provider-key`, leaving onboarding). The feed banner calls `getProviderKey` and shows only when `has_key` is false and `sessionStorage` has no dismissal.
- **Preferences:** `initialForm` applies threshold 50 and `India` only when `saved` is false (and no locations came back).
- **Verification (local):** `test_feed.py` 48 passed (14 new tests), `test_feed_perf.py` 1 passed, `test_auth.py` + `test_isolation.py` + `test_health.py` 170 passed (fresh postgres:17, UTC); lint-imports 8 kept; exposed-schema check passed. Web: lint, typecheck, `npm test` 149 pass, build clean; `/` served by `next start` links the Apify card to `/signup` when signed out. The full API suite was not run locally (CI runs it); signed-in pages were not exercised in a browser.

## Spec Change Log

## Review Triage Log

## Verification

**Commands:**
- `cd api && uv run pytest -q` -- all pass (fresh Postgres 17, 127.0.0.1, timezone=UTC)
- `cd api && uv run lint-imports && uv run python scripts/check_exposed_schema.py` -- clean
- `cd web && npm run gen:api && npm run lint && npm run typecheck && npm test && npm run build` -- clean
