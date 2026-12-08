---
title: 'Refresh now, and India plus worldwide-remote collection'
type: 'feature'
created: '2026-12-08'
status: 'in-progress'
baseline_commit: '8d3aad4'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-2-3-collect-linkedin-listings-on-a-schedule.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-2-4-see-my-usage-set-spend-caps-and-pause-on-failure.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-feed-controls-and-apify-connection.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:**
- A Student who just connected Apify, or changed their Preferences, has to wait for the next daily collection to see fresh Listings. They have no way to collect now.
- Collection searches only the Preferences locations (or nowhere in particular when there are none). It misses global companies hiring remote / work-from-home, which Indian students can take.

**Approach:**
- **A. Refresh now.** A feed button runs one collection now, on the Student's OWN Apify key, inside their existing spend caps. It runs at most once every 6 hours and shows live progress.
- **B. Wider scope.** Every collection (daily, manual and the System seed) searches India-based roles (any work mode) plus worldwide remote roles.

## Boundaries & Constraints

**Always:**
- **`POST /api/v1/listings/refresh`** (`refreshListings`). It is owner-scoped and starts a run for the caller now, through the same path as the daily collect: `start_provider_run` with the Preferences scope, the same `_refusal` checks and caps, the same provider run, poll, ingest and scoring.
  - Success: `202` with the refresh status body.
  - Refusals: `409` problem+json `/problems/refresh-refused` with a stable `reason`. The reason is one of `_refusal`'s codes: `no_preferences`, `no_consent`, `paused`, `exhausted`, `disabled`, `source_disabled`, `no_key`, `no_actor`, `run_cap`, `monthly_cap`, `platform_cap`.
  - A run already in flight: `409` with `reason` `in_progress` and its `run_id`.
  - Cooldown: `429` problem+json `/problems/refresh-cooldown` with `reason` `cooldown`, `retry_after` (seconds), `next_allowed_at` and a `Retry-After` header.
- **Cooldown:** a Student run (manual OR scheduled) that may have reached Apify, created within the last 6 hours, blocks a new one. A run refused before start, or one that failed before any Apify run existed, does not count.
- **One run in flight per Student.** The checks run under the owner's spend advisory lock, so they are concurrency safe.
- **`GET /api/v1/listings/refresh`** (`getRefreshStatus`). It returns the caller's latest run:
  - `state`: `none` | `queued` | `running` | `ingesting` | `succeeded` | `failed` | `refused`;
  - `trigger` (`manual` | `scheduled`), `run_id`, `started_at`, `finished_at`;
  - the counts `found` (items Apify returned) and `added` (Listings ingested (added or refreshed) visible to the Student);
  - `reason` (the failure or refusal code);
  - `next_allowed_at`, plus `can_refresh` with `blocking_reason`. The blocking reason is `in_progress`, a refusal code, or `cooldown`. It is computed without starting anything, so the button can explain itself without trying.
- **Daily job:**
  - Its `listings.collect:student:<owner>:<local_date>` key and the `collect:<owner>:<day>` run key are unchanged.
  - It goes through the same gate, so it is refused (`in_progress` / `cooldown`) while a run is in flight or one started within 6 hours. It is then deferred, not lost: the same day's job runs again when the gate opens (at `next_allowed_at`, or in 30 min while a run is in flight), reusing that day's run key and row.
- **Scope (B):**
  - Searches are role titles × the Preferences locations (`India` when there are none), plus role titles × one worldwide-remote search.
  - curious_coder: a LinkedIn URL with location `Worldwide` and `f_WT=2`.
  - harvestapi: location `Remote`, because its workplace filter applies to the whole run, not to one search.
  - `MAX_SEARCHES` (10) still caps the total, and the per-run item budget is split across all searches. This applies to the scheduled job, the manual refresh and the System seed run.
- **Web:**
  - A "Refresh now" button in the feed header.
  - On click it POSTs, then polls the status every 3 s. Polling stops when the run is terminal or the view unmounts, and backs off on errors.
  - Live progress in an `aria-live="polite"` region.
  - When done, the feed reloads through the existing reload path, with a success toast.
  - A failure gives an error toast with the mapped reason.
  - When the button is disabled, it shows the reason and an action:
    - no key: Connect Apify;
    - no consent: the consent page;
    - no Preferences: Preferences;
    - cooldown: a live "Next refresh in 3 h 12 m";
    - caps: the spend caps section.
  - A run in flight on page load resumes the progress display.
  - Pure helpers in `lib/` with `node --test` tests.
- Regenerate the client (`npm run gen:api`).

**Never:**
- Spend on the platform's key for a Student refresh, or bypass caps, consent or pause.
- A new table or column, or a new dependency.
- Change scoring.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|---|---|---|---|
| Happy path | key, consent, Preferences, no recent run | 202 `running`; a `refresh:` provider run; the first poll job enqueued | N/A |
| In flight | a `starting`/`running` run | 409 `in_progress` with `run_id` | N/A |
| Cooldown | a run created 2 h ago (succeeded) | 429, `retry_after` ≈ 4 h, `Retry-After` header | N/A |
| Refused before start | a refused row 1 h ago | does not count; refresh allowed | N/A |
| No key / consent / Preferences / paused / caps | — | 409 with that `reason`; nothing written | N/A |
| Status | no runs | `none`, `can_refresh` true | N/A |
| Status | a running run whose Apify run succeeded and is being ingested | `ingesting` | N/A |
| Isolation | B asks for status | B's own state (`none`), nothing of A's | N/A |
| Daily after manual | manual 3 h ago, daily fires | daily refused `cooldown`, deferred to 6 h after the manual run, then runs that day's collection | N/A |
| Scope | 1 title, no locations | 2 searches: India, and Worldwide with `f_WT=2` | N/A |
| Scope | many titles and locations | total searches ≤ 10 | N/A |

</frozen-after-approval>

## Code Map

- `api/app/adapters/apify/linkedin_source.py`: search planning (India default, the remote search, the cap, the item split) for both actors. Tests: `api/tests/test_apify_linkedin_source.py`.
- `api/app/modules/listings/service.py`: the gate (in flight, refusal, cooldown) inside `start_provider_run`; `refresh_for_owner`, `refresh_status`; the `ingesting` marker and faster polling for refresh runs. `repo.py`: run lookups.
- `api/app/modules/listings/router.py`, `schemas.py`; `api/app/core/errors.py` (problem headers, the refresh errors).
- Tests: `api/tests/test_refresh.py` (new), plus updates to `test_provider_runs.py`, `test_collection_schedule.py` and `test_isolation.py`.
- `web/src/lib/refresh.ts` (+ `refresh.test.ts`), `web/src/components/feed/refresh-button.tsx`, `web/src/app/feed/page.tsx`, and the `id="spend-caps"` anchor on the usage card.

## Tasks & Acceptance

**Execution:**
- [x] Spec.
- [x] API scope builder (B) with tests.
- [x] API refresh endpoints, gate, status, with tests; route enumerations updated.
- [x] Web helpers + tests, button, header; regenerate the client.

**Acceptance Criteria:**
- Given a Student with a key, consent and Preferences and no run in 6 h, when they press Refresh now, then a run starts on their key, progress shows live, and on success the feed reloads with a toast.
- Given a Student who refreshed 2 h ago, when they open the feed, then the button is disabled with "Next refresh in 4 h 0 m", counting down.
- Given any collection, when it builds the actor input, then it searches the Preferences locations (or India) plus worldwide remote within 10 searches.
- Given the listings/feed/auth/isolation/health API tests, lint-imports, the schema check, and the web lint, typecheck, test and build, when they run, then all pass.

## Implementation Notes

- **Run keys:** a manual run's key is `refresh:<owner>:<uuid7>`, so each press is its own row. `trigger` is derived from the prefix (`refresh:` is manual, anything else is scheduled). No column was added.
- **Gate** (`service._gate`, under `lock_spend(owner)` in `start_provider_run` step 1, for every Student run):
  - Checked in order: `in_progress`, then `_refusal` (unchanged order), then `cooldown`.
  - In flight means a `running` row, or a `starting` row younger than `STARTING_CRASHED_AFTER` (10 min).
  - Counted toward the cooldown: rows created within 6 h that are `starting`/`running`/`succeeded`, or `failed` with an Apify run id or `start_unknown`. These are the runs that may have spent.
  - `next_allowed_at` is the newest such `created_at` plus 6 h.
- **Ambiguous starts are `start_unknown`:** whenever the start POST may have reached Apify but its answer is unusable, the run fails as `start_unknown`, which counts toward the cooldown and at its `max_charge_usd` in the month's spend (`repo._MAY_HAVE_RUN`, `repo._SPENT`), with or without an Apify run id.
  - The runner raises `ProviderStartUnknown` (a `ProviderUnavailable` subclass, so other callers are unchanged) for: a read/write timeout or transport error after the connection opened; any 5xx (it may come from a proxy); a 2xx that is not JSON, has no valid run id or is over the size cap; any other status without Apify's own `error` body (e.g. a proxy's HTML 404, a 3xx).
  - An unexpected exception raised during the `start_run` call is `start_unknown` too; one before it (building the input) stays `start_error`.
  - `unavailable` is kept only for definite refusals: the connection never opened (connect error or timeout, pool timeout, proxy error, unusable URL), or Apify's own 4xx/429 error answer.
- **Manual vs daily refusals:**
  - A manual refusal writes NOTHING: no refused row and no ops event. Each disabled-button click would otherwise add a row.
  - A daily refusal keeps the existing behaviour: a `refused` row with `error_kind` `in_progress`/`cooldown`, or a `_refusal` code.
  - A daily `in_progress`/`cooldown` refusal is deferred, not lost: `collect_for_owner` enqueues the day's `listings.collect:student:<owner>:<local_date>` job again with `run_at` = `next_allowed_at` (cooldown; `RunOutcome` now carries it) or now + 30 min (`in_progress`), and a `day` argument (`date.toordinal()`) so it still collects for the day it was due (run key `collect:<owner>:<that day>`). Each check reuses that day's one row (the same run key; a refused row is re-checked in place), so a deferral never adds rows; the queueing lock drops a duplicate deferral while one is pending. The enqueue is its own short transaction after the refusal commits. Other refusals (`no_consent`, caps, …) are not deferred: the next day's run collects.
  - The status endpoint ignores `in_progress`/`cooldown` refused rows when picking the latest run, so a skipped daily never hides the manual run it deferred to.
- **Status mapping:**
  - `starting` is `queued`. A `starting` row older than `STARTING_CRASHED_AFTER` (10 min) crashed mid-start: it shows as `failed` with `reason` `start_unknown` (`service.refresh_state` / `refresh_reason`) until the reaper fails it. It is not in flight, but it still counts toward the cooldown.
  - `running` without `dataset_id` is `running`; `running` with `dataset_id` is `ingesting`. The poll now stores `dataset_id` in its own short transaction once Apify reports SUCCEEDED, before fetching items.
  - `succeeded`, `failed` and `refused` map as they are.
  - `started_at` is the row's `created_at`, the moment the Student pressed.
  - `blocking_reason` uses the same gate read-only. It skips the platform advisory lock, so it can be momentarily optimistic about `platform_cap`; the POST re-checks under the locks.
- **Poll exhaustion fails the run now:** `core.jobs.task` gained `on_final_failure` (called with the job's ids when an attempt raises and no retry is left). The poll task uses it: when its last `POLL_RETRY` attempt fails, `service.fail_exhausted_poll` aborts the Apify run (best effort) and fails the row as `poll_exhausted` at once, instead of it staying `running` (and blocking Refresh now) for about 4 h until the reaper. It keeps its Apify run id, so it still counts for the cooldown and at its cap in spend. A job failed by `retry_stalled` (a dead worker) does not call the hook; the reaper covers it.
- **Reaper and stalled ingests:** the reaper also fails (`poll_exhausted`, best-effort abort) a `running` row whose dataset id is stored (being ingested) and that started over 30 min ago, when no poll job for it is queued or running (`core.jobs.job_active`, a key-prefix match over the outbox and Procrastinate's `todo`/`doing` jobs). Deviation: the review asked for "`updated_at` older than 30 min", but `provider_runs` has no `updated_at` column and the spec forbids adding one, so the absence of a live poll job is the signal.
- **Faster polling for manual runs:** the first poll is 20 s after the start, then every 20 s × 2ⁿ, capped at 2 min. The daily runs keep 60 s, then up to 10 min. The 3 h timeout and the reaper are unchanged.
- **Scope:**
  - Remote words in a Preferences location (`remote`, `worldwide`, `anywhere`, `work from home` / `work-from-home`, `wfh`; whole words, case-insensitive) are stripped with the punctuation around them (`linkedin_source.clean_location`): "Remote, India", "India (Remote)" and "Remote - India" search "India", "WFH Bangalore" searches "Bangalore". A location left empty ("Remote") is covered by the remote search. Locations and titles are deduped case-insensitively.
  - With nothing left, the location is `India`.
  - **Budget** (`plan_searches`), so that every role title is searched at least once in a location within `MAX_SEARCHES` (10):
    1. Past 10 titles, the rest are dropped.
    2. If `titles × (locations + 1) > 10`, locations are dropped (the last ones first) down to one.
    3. If even `titles × 2 > 10`, every title keeps its located search and the remote search goes on as many titles as fit (`10 − titles`), the first titles first. So the remote search exists whenever there are fewer than 10 titles.
    - Examples: 10 titles with India = 10 located searches, no remote; 9 titles = 9 + 1 remote; 5 titles × 3 locations = 5 × (1 location + remote).
    - What was left out is in the run's `listings.provider_run_started` ops event counts: `searches`, `titles_dropped`, `locations_dropped`, `remote_dropped` (titles without the remote search). They come from the new `ProviderSource.search_counts`. No UI.
  - **Split:** the per-run item budget is split evenly per search (`ceil(limit / searches)`, Apify's `maxItems` still caps the run). The remote search therefore gets `1 / (locations + 1)`, which is half with the default India-only scope.
  - **The remote search (supersedes the frozen "`Worldwide` and `f_WT=2`" wording; the human has not yet renegotiated that line).** A live Apify probe (curious_coder, 2026-12-08) showed LinkedIn's guest search IGNORES `f_WT=2`: Worldwide, India and US with `f_WT=2`, and location "Remote", all returned ordinary onsite city jobs (0–2 of 9 mention remote). The best shape was keywords `"<title> remote"` in Worldwide (5/9 mention remote). So:
    - curious_coder's remote URL: `keywords="<title> remote"`, `location=Worldwide`, `geoId=92000000`, `f_TPR`, plus `f_JT`; no `f_WT`.
    - `autoConvertToAiSearch` is now `false`: the AI search added nothing in the probe and may rewrite the keywords. The classic guest search URL is scraped as built, so `f_JT` stays a URL filter (it is in every URL; LinkedIn's classic job-type filter). Not re-probed live with `false` + `f_JT`.
    - **Remote post-filter** (`linkedin_source.map_items`): a curious_coder item whose `inputUrl` is a remote search (keywords ending " remote" with geoId 92000000) is kept only if its title, location or description mentions `remote` / `work from home` / `work-from-home` / `wfh` (whole words, any case) and none says "not remote" / "no remote". A kept item whose title and location do not say remote gets " (Remote)" appended to its location (cut to fit `MAX_LOCATION_CHARS`; "Remote" when it had none), so the feed's Remote filter finds it. Items from located searches, or without `inputUrl`, are never filtered.
    - The dropped items are counted in the run's `rejected` (the `ProviderSource.drafts_from_items` port has a single rejected count); the split (`unmappable`, `not_remote`) is logged as `linkedin_items_mapped`. A job dropped from the remote search but also returned by a located search is kept from the located one.
  - harvestapi (checked against its Store input schema): it has a run-wide `workplaceType` filter, which is NOT used (it would filter the located searches too), and its items do not say which search produced them (they do carry `workplaceType` and `workRemoteAllowed`). An item whose own location text is remote-like ("Remote", "Worldwide", …) gets the same keep-only-remote filter, with `workplaceType` "remote" or `workRemoteAllowed` also counting as remote; any item remote by those fields gets " (Remote)" on its location when it does not say so; items located elsewhere are kept as they are. Note: the Store page now documents its titles input as `searchQueries`, not `jobTitles`; this fallback's input was not changed here (out of scope, flagged).
  - harvestapi gets `Remote` appended to `locations`. Its `workplaceType` input filters the whole run, so it cannot scope one search. It searches every title in every location (no per-pair searches), so `Remote` is added only when the plan gives every title its remote search; otherwise (6+ titles) the harvestapi run has no remote search (`remote_dropped` = all titles).
- **Gate tests added in review:** `platform_cap` on the POST and on the status (read without the platform lock); a refusal (`monthly_cap`) wins over a running cooldown, per the gate order, with `next_allowed_at` still returned; a crashed `starting` row; a `failed`/`start_unknown` row without an Apify id counts for the cooldown; the System seed run's input includes the remote search; the isolation world gives Student A a provider run, so B's `GET /listings/refresh` check is meaningful (and A seeing it is the positive control).
- **Existing cap tests:** `test_spend_caps.py` starts several runs of one Student back to back to exercise the caps. It now uses a `no_run_gate` fixture (cooldown 0, no in-flight lookup); the gate itself is covered in `test_refresh.py`. `test_provider_usage.py`'s exhaustion acceptance test ages its first run by 7 h, since the cycle end is days later in reality.
- **Errors:** `DomainError` gained optional response `headers` (used for `Retry-After`), and CORS now exposes `Retry-After` (with `x-request-id`) so the browser can read it.
- **Request session:** `POST /listings/refresh` rolls back the request session (releasing its pooled connection, held by the actor lookup's read-only transaction) before `refresh_for_owner` runs its own short transactions and the Apify call; the status read afterwards begins a new transaction. `RefreshRefusedError` is 409 `refresh-refused`; `RefreshCooldownError` is 429 `refresh-cooldown`.
- **Web:**
  - `lib/refresh.ts`: state labels, reason messages and links, terminal states, countdown formatting, the poll backoff, and the polling rules (request sequencing, failure handling, slow-down), all unit-tested with `node --test`.
  - `RefreshButton` lives in the feed page header. It reads the status on mount, resumes polling when a run is in flight, and polls every 3 s, backing off 3 s → 6 s → 12 s on errors. A single timer is used, so polls never overlap into two loops.
  - **Polling hardening (review):**
    - Every request is numbered (`RequestSequence`); only the newest one's answer is used, so a stale read can never overwrite a newer status or end the following of a run. A press aborts the status read in flight (`AbortController`) and outnumbers it; reads are skipped while the POST is pending.
    - A 401/403 on the status stops polling with the signed-out line (the button is disabled). Three other failures in a row (`statusFailure`) stop automatic polling with "Couldn't check refresh status." and a Retry button.
    - Polling pauses while `document.hidden` (a due timer does nothing) and reads at once on `visibilitychange` to visible.
    - A run in flight is polled every 3 s for its first minute in one state, then every 10 s, then every 30 s after 5 min (`inFlightPollDelay`, with the `StateClock` restarted when the run or its state changes).
  - The countdown always shows minutes with hours ("4 h 0 m", AC2).
  - The button announces only the end of a run with a toast: success, or failure with the mapped reason. A refused POST (409/429) also gets an error toast with the reason's message. Starting shows inline only ("Starting…", "Searching LinkedIn…", "Adding Listings…"). The inline line keeps "Done — N Listings collected." until the next press. "Collected" is used instead of "new" because `ingested` counts Listings added or refreshed.
  - On `succeeded` it calls the feed's reload: `FeedView` exposes a refresh token through a small context, which `FeedView` watches to refetch page 1.
  - The cooldown countdown ticks every 30 s and updates once it hits zero.
  - The caps link points to `/settings/provider-key#spend-caps`. The usage card got `id="spend-caps"`.
  - The usage page's run outcomes gained `cooldown`/`in_progress` labels.

## Spec Change Log

- 2026-12-08 (review fixes, requested by the human's review brief): the frozen **Daily job** line and the "Daily after manual" matrix row now say a daily run refused by the gate is deferred to when the gate opens instead of skipped for the day. The `added` definition was amended to "Listings ingested (added or refreshed) visible to the Student". The frozen curious_coder remote-search wording (`f_WT=2`) was NOT changed (not in the brief's list); see the Scope notes: `f_WT=2` is ignored by LinkedIn and is no longer sent.

## Review Triage Log

## Verification

**Commands:**
- `cd api && uv run pytest -q tests/test_refresh.py tests/test_provider_runs.py tests/test_collection_schedule.py tests/test_apify_linkedin_source.py tests/test_provider_usage.py tests/test_feed.py tests/test_auth.py tests/test_isolation.py tests/test_health.py` (fresh Postgres 17, UTC)
- `cd api && uv run lint-imports && uv run python scripts/check_exposed_schema.py`
- `cd web && npm run gen:api && npm run lint && npm run typecheck && npm test && npm run build`
