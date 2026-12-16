---
title: 'Only new jobs, and Refresh now for every source (v1.0.15)'
type: 'feature'
created: '2026-12-16'
status: 'in-progress'
baseline_commit: 'b2e9b92'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-personal-sources.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-fresher-polish.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-refresh-now-and-remote-search.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** (1) Naukri and Wellfound runs pay for every posting on every run, including the ones the Student already has. The owner rejected the cheap fix (a lower job limit): the best match may sit in the missed pool. (2) "Refresh now" starts only the LinkedIn collection; a Student with Naukri, Wellfound or Unstop on gets nothing from it.

**Approach:** Pay only for postings that are new since the Student's last successful run, without missing any (Naukri's incremental mode with a per-Student state key; Wellfound's `fromDate` from the last succeeded run; a visible `hit_limit` flag when a run was cut off; age-based expiry so "not returned" no longer means "gone"). Then one click on "Refresh now" starts LinkedIn plus a run of each source the Student turned on, with a cost shown first, a per-source cooldown and a per-source status line.

## Boundaries & Constraints

**Always:**
- `maxResults` is never lowered (Naukri 100, Wellfound 30).
- Personal rows stay private to the Student; no new data about a Student leaves the database (the Naukri state key is a hash, never an id or a title in clear).
- The one spend path stays `service.start_provider_run`; every start is under the owner's spend lock and the Student's per-run and monthly caps. The cap math uses the worst case (each source's own `max_charge_usd`, never the average).
- A source the Student has off is never run. A missing Apify key or consent never starts a run; the status says why.
- `import-linter` (httpx only in `app.adapters`), `check_exposed_schema`, generated client in step with the API.

**Never:**
- No e2e test may click anything that starts an Apify run or changes a setting.
- No raw item is stored; no secret is printed or logged.

## Decisions

### Part A: only new jobs, no missed jobs

1. **Naukri** (`blackfalcondata/naukri-jobs-feed`, input schema read from the actor's latest build): `incremental: true` plus `stateKey`. The actor keeps its state in the Apify account that runs it (the Student's own), and emits only NEW / UPDATED jobs (`emitUnchanged` and `emitExpired` stay off). The **state key** is `cl-` + the first 32 hex digits of SHA-256 over: the owner id, the role titles used (case-folded, in order), the place, the experience cap, the source's `enabled_since` and the id of the Student's latest failed-or-ambiguous run of the source (see 4). So:
   - a Student who changes role titles, location or experience gets a **new key**, and so a full first read of the new search; their old key is simply never used again;
   - a Student who turns the source off and on again gets a new key (their rows were expired when it went off, so they must come back);
   - after a run that may have been charged but never ingested (failed on our side after the actor finished), the next run uses a new key, so nothing the actor marked "seen" can be lost.
2. **Wellfound** (`blackfalcondata/wellfound-scraper`; it has no incremental mode that fits one-run-per-search, but it has `fromDate`): `fromDate` = the **start of the Student's last succeeded Wellfound run, minus one day**, never older than 14 days ago (the v1.0.14 window). It is **14 days** when there is no earlier succeeded run (since `enabled_since`), when the last one is older than 14 days, or when the role title used last time is not the one used now. `maxResults` stays 30.
3. **Visible misses (`hit_limit`).** A succeeded run whose item count equals its `max_items` records `provider_runs.hit_limit = true`; Settings → Job sources shows "The last run reached its limit; there may be more jobs." For Wellfound, when the previous succeeded run hit its limit, the next window **does not advance**: `fromDate` is the earlier of that run's `fromDate` and the oldest posting date it returned (both stored on the run: `window_from`, `oldest_posted_at`), still never older than 14 days. A limited Naukri run needs no rule: its state records what it emitted, so the next incremental run continues with the unseen jobs (checked live, see Verification).
4. **Dedupe across runs.** Ingest already upserts on `(source, source_job_id)`: a repeat refreshes the row, clears an expiry and moves `last_seen_at`; no second row is made. The repeat's extraction cost is small (incremental runs return few repeats) so no extra skip is added; a test pins the behaviour.
5. **Expiry for Naukri and Wellfound (the main regression risk).** With incremental runs "not returned" no longer means "not seen". The rule "unseen for N days AND N succeeded runs since" is **removed** for them. They expire when: the posting date is more than **45 days** old (`posted_at`), or there is no posting date and the row was last seen more than **30 days** ago, or the Student has the source off (unchanged). Unstop keeps its pass-based rule and the 30-day unseen cap. A row an incremental run does not return is never expired for that reason alone.
6. **Estimate.** Settings says "up to $X a run (usually much less: only new jobs are paid for)" for Naukri and Wellfound. The numbers stay the worst case (a full run at `max_items`), and are what the caps use.

### Part B: Refresh now for every source

7. **One click, all sources the Student has on.** `POST /listings/refresh` starts, in this order: LinkedIn (as today), Naukri, Wellfound (each only when the Student has it on), and Unstop (a free read of the public site for that Student, in a job). One `batch` id ties the run keys together: LinkedIn keeps `refresh:<owner>:<id>`; a source's key is that plus `:<source>`.
8. **Cost, cap and order.** Each start goes through `start_provider_run` under the owner's spend lock, so the monthly cap is checked against what is already committed, including the runs this click just started: **what fits runs, in the order LinkedIn, Naukri, Wellfound; what does not is skipped with `monthly_cap`**. Never above the cap. Before the click, `GET /listings/refresh` gives a plan: each source's estimate and worst case, whether it would run, and why not (cooldown, monthly cap...), plus the total and the budget left; the button's confirmation text shows "LinkedIn about $0.20, Naukri up to $0.05, ..., about $0.31 in total, $2.10 left this month".
9. **Cooldowns, per source.** LinkedIn: 6 hours, as today. Naukri and Wellfound: **2 hours** for a manual refresh (their scheduled cooldown, cadence less 30 minutes, is unchanged; a manual refresh pushes the next scheduled run back as it already does for LinkedIn). Unstop: 1 hour. A source in cooldown or already running is **skipped with its reason** ("Naukri ran 40 min ago; skipped"); the others still run. The refusal behaviour of the old button stays: when **nothing** can start, the POST is refused exactly as before (409 `in_progress` / a refusal code, 429 `cooldown` with `Retry-After`), using LinkedIn's reason first; and when the Student has no source on, the click is exactly the old LinkedIn-only click.
10. **Status.** `GET /listings/refresh` keeps its fields (they now describe the **latest refresh batch as a whole**: the worst state, the sums, the batch's start) and adds `sources` (one line per source of the batch: `waiting` while an earlier source is not started, `queued`, `running`, `ingesting`, `succeeded` with `added`, `failed` / `skipped` with `reason` and when it last ran) and `plan`. Skipped sources are stored as `refused` run rows with the batch's key, so a reload shows them; such rows never count toward a cooldown or the spend and are left out of Settings → Job sources' "last run". The polling is the existing one; "N new jobs from this refresh" counts the feed's new cards since the batch's start, which includes every source.
11. **Unstop for one Student.** A `listings.refresh_unstop` job (`provider_run_id`) reads Unstop's public search once, keeps what the shared read keeps, and ingests it privately for that Student with their job types, marking them served. It is tracked by a `provider_runs` row with purpose `unstop` (no Apify run: `status` goes `starting` to `succeeded` / `failed`, `max_charge_usd` 0).
12. **Not changed.** A source's regular schedule; the privacy model; sources the Student turned off are never run and never shown as skipped.

## Data model (migration 0028)

- `provider_runs.hit_limit boolean NOT NULL DEFAULT false`, `window_from date`, `oldest_posted_at timestamptz` (all nullable but `hit_limit`; metadata-only).
- `personal_sources.enabled_since timestamptz` (set when a source goes from off to on; backfilled from `updated_at` for the rows now on).
- `provider_runs_purpose_check` adds `unstop`; `provider_runs_running_has_run_id_check` and `provider_runs_caps_check` exempt `unstop` (no Apify run, no charge).

## API changes

- `RefreshStatus` gains `sources: RefreshSourceStatus[]`, `plan: RefreshPlan`.
- `PersonalSourceOut` gains `hit_limit: bool` and `incremental: bool`.
- No new endpoint.

</frozen-after-approval>

## Implementation Notes

Part A (commit ef799ea)
- Naukri sends `incremental: true` and a `stateKey` = `cl-` + the first 32 hex of SHA-256 over
  the Student's salt and the search-defining keys (titles, locations, experience, job types). The
  salt is `owner | enabled_since | last lost run id`, hashed, never a raw id. A changed role title
  or location, a toggle off and on (`enabled_since` moves), or a run whose result was lost all
  produce a new key, so nothing new is ever skipped. Apify keeps the state per account, so the
  key must be unique per Student.
- Wellfound (see the Spec Change Log, patch round 1, for why this replaced the moving
  `fromDate`): runs with `incrementalMode: true` and a `stateKey`. The key hashes the same salt as
  Naukri's with the search INCLUDING `fromDate`, and the date is held still for the life of a
  key: the date the last succeeded run used (`provider_runs.window_from`) while it searched the
  same role title and is at most 44 days old; otherwise a new window of 14 days back with a new
  key. A run that stops at its limit is therefore continued by the next one (same date, same
  key); nothing posted between two runs is missed. `maxResults` stays 100 / 30.
- Both state keys are case-folded and space-collapsed (a case-only edit keeps the key; a title
  reorder is a new search), and include the Student's job types: the actors cannot filter by job
  type, so jobs of a type the Student did not want were emitted (marked seen) and dropped, and
  would never return when the preference widens; a new key reads them again.
- `provider_runs` gains `hit_limit`, `window_from`, `oldest_posted_at`; `personal_sources` gains
  `enabled_since`. `hit_limit` is true when a run returns exactly `max_items`; Settings shows
  "The last run reached its limit; the next run continues with the rest." (Naukri, Wellfound:
  verified live) or, for an Unstop read that missed a page, "The last read was partial; some jobs
  may be missing until the next read." `oldest_posted_at` is still recorded, for information.
- Expiry for Naukri and Wellfound is by age (posted over 45 days ago, or no posting date and not
  seen for 30 days), plus the toggle-off rule and pins. Unstop keeps its 30-days-unseen rule. The
  old "not returned by the last runs" rule is gone for the incremental sources, because an
  incremental run does not return the jobs it has already emitted.
- Cost copy says "at most ... usually much less: only new jobs are paid for"; the cap math is the
  unchanged worst case.

Part B (commit a4294b2 and the web commit)
- `refresh_for_owner` loops LinkedIn, then each enabled Apify personal source (Naukri, Wellfound),
  then Unstop, through the one spend path `start_provider_run`, each with its own gate and its own
  cooldown. A source that cannot start is skipped with its reason; the click fails (409/429, as
  before) only when nothing started, and then writes nothing. Sources the Student has off, or that
  lack a key or consent, never start.
- Manual cooldowns for personal sources: Naukri and Wellfound 2 h, Unstop 1 h (LinkedIn keeps
  its own). Skip rows are stored as `refused` rows with `refresh:` run keys and are left out of
  Settings and usage. Unstop is tracked by a `provider_runs` row with purpose `unstop` (no spend,
  no Apify run id; the constraints exempt it) and a `listings.refresh_unstop` job that serves
  only that Student.
- The status aggregates the click: any run in flight is the click's state; otherwise succeeded if
  any source succeeded, else failed, else refused. `sources` has one line per source (waiting,
  queued, running, ingesting, succeeded with added, failed with reason, skipped with reason) and
  `plan` says what a click would start, its worst-case total and the budget left (cumulative
  reservation in the order LinkedIn, Naukri, Wellfound, so what does not fit says `monthly_cap`).
- Web: a persistent plan line under the button (no extra confirm step: the estimate is always on
  screen before the click), a line per source while it runs and when it ends, a done message that
  sums all sources, and the dashboard card copy. The new-jobs count uses the batch start.

## Spec Change Log

- 2026-12-16: Plan shown as a persistent line instead of a confirm dialog (the estimate is visible
  before every click, and a dialog would block the dashboard card's one-click use).
- 2026-12-16: Expiry for Naukri and Wellfound no longer depends on "not returned"; Unstop keeps it.
- 2026-12-16: Unstop gets a `provider_runs` purpose so its status line and cooldown work like the
  others; migration 0028 widens the purpose check and the constraints exempt it.

Patch round 1 (review findings on PR #45), 2026-12-17

1. **Wellfound limit continuation (Decision 2 and 3, replaced).** The moving `fromDate` could not
   continue a limited run: the actor does not sort by date, so the same top 30 came back and the
   cut-off jobs were never reached. The actor's real input schema (read from its latest build)
   has `incrementalMode` + `stateKey`, `fromDate`, `toDate` and `maxPages`, but no offset or page.
   Checked live on the owner's seed key (three runs, same key and date, `maxResults` 3): they
   returned 3, 3 and 3 DIFFERENT jobs, none twice, so the actor marks only what it emitted, as
   Naukri's does. Options weighed: (a) narrower date slices over successive runs: needs the
   unsorted results' coverage to be known per slice, so it can still miss; (b) a bigger
   `maxResults` (and a higher cap) after a limited run: raises spend and still has a limit;
   (c) the actor's own state: exact, free of extra spend, and cheaper (repeats are not charged).
   Chosen (c). The one thing not checked live is a CHANGING `fromDate` under one key (the actor
   says a changed filter is a new universe), so the date is part of the key and held still: the
   window and the key rotate together, at most every 44 days (one re-read of at most a few runs'
   worth of already-stored jobs, deduped by ingest). `maxResults` is unchanged, as is every cap.
   `window_from` is the anchor; `oldest_posted_at` stays informational. Tests: two (and three)
   consecutive limited runs keep the same date and key, pure and DB.
2. Unstop's Refresh now ignored the admin kill switch (`sources.enabled`): `_unstop_gate` refuses
   with `source_disabled` and the job checks again before it reads anything.
3. Unstop row stuck `running`: the job body after the `running` update is wrapped; a failure
   fails the row as `read_failed` (logged, not re-raised, so a retry cannot leave it); the hourly
   reaper fails an Unstop row `running` over 15 minutes as `read_stalled`.
4. `refresh_for_owner` catches any exception per source. With nothing started yet it re-raises
   (the old behaviour); otherwise it logs and stores that source as a `failed` row
   (`start_error`, no Apify run, counted toward no cooldown or spend) and carries on. A rejected
   key on LinkedIn pauses the account, so the later sources are skipped as `paused`.
5. When nothing can start, `next_allowed_at` (status) and the 429's `retry_after` /
   `next_allowed_at` are the EARLIEST unlock over the plan lines in cooldown, not LinkedIn's six
   hours. The web re-reads the status when that time passes (it already used the field).
6. Both state keys case-fold the search (spec Decision 1) and include the Student's job types
   (the actors cannot filter by type). Whitespace-only differences keep the key; a title reorder,
   a place or a job-type change is a new key. Tests for each.
7. Web: when the POST throws (timeout, dropped connection) the button resumes polling, as
   sources may already have started.
8. Naukri `hit_limit`: verified live (see Verification: runs of 8, 8 and 1 different jobs under one
   key) that a capped run marks only the jobs it emitted, so no salt rotation is needed and the
   Settings wording is "the next run continues with the rest". Wellfound says the same, now that
   (1) makes it true. Unstop's `hit_limit` (a partial read) is shown in Settings with its own text.
9. Tests added: monthly cap (LinkedIn skipped while Naukri and Wellfound run; an in-flight run
   using the budget; one unit over; exact `total_usd` / `budget_left_usd`; skip rows change
   neither spend nor `next_allowed_at`; Unstop never capped), migration 0028 on its own
   (backfill, constraints, downgrade with data), the manual cooldown edges (1 h 55 / 2 h 05;
   59 / 61 min), a real click followed by the scheduled sweep, an unexpected source failure, the
   rejected-key case, Unstop (kill switch, crash, reaper, served time, job types, partial read),
   a null-dated row just seen, and eviction. The vacuous credential test now proves the guard.
10. Hardening: `wellfound_since` clamps to today; posting dates before 2000 or more than a day in
    the future (digit strings such as "20261216" read as 1970) are dropped to NULL in the Naukri,
    Wellfound and Unstop mappers; a Student's own Naukri / Wellfound rows are exempt from pool
    eviction (their actor state counts them as seen, so an evicted job would never return; age
    expiry bounds them); waiting lines are derived from the click (only sources after the last one
    with a row, on before the click began); the plan text says "About $X in total" (the worst
    case, as the sum of the Apify caps); the plan and per-source lines sit in a polite live
    region; the feed and dashboard e2e specs abort any write to `/listings/refresh`.
    Status polling now runs the gates for up to four sources per read, about four times the old
    load, on indexed, lock-free queries; the web already slows polling after one and five
    minutes, so this is documented, not cached.
11. Two tabs pressing at once can split one batch across two keys (cosmetic: the status reads
    the latest key). Not fixed: reusing the batch in flight would turn a second click into an
    idempotent 202 instead of the refusal the button has always given.

## Verification

- API: 20 new pure tests (`tests/test_refresh_incremental.py`), 23 DB tests for Part B
  (`tests/test_refresh_sources_db.py`), age-expiry and only-new-jobs tests in
  `tests/test_personal_sources_db.py`. DB tests run in CI only (no Docker locally); 593 DB-free
  tests passed locally. `uv run lint-imports`: 9 kept, 0 broken.
- Web: `npm run lint`, `tsc --noEmit`, `npm test` (320 pass), `npm run e2e:typecheck`,
  `npm run build` and `npm run gen:api` (client committed). New read-only e2e: the plan line and the
  status API's `plan`/`sources`, and `incremental`/`hit_limit` in the personal-sources API; no
  Refresh click, no toggle.
- Live (SEED token, about $0.02 in all, token never printed): Naukri, same `stateKey`, three runs
  of a golang search with `maxResults` 8 returned 8, 8 and 1 different jobs, no job twice (so a
  limit-capped run is continued by the next one). Wellfound accepted `fromDate` and returned only
  postings on or after it (5 items, $0.01); its results are not sorted by date. A second Wellfound
  check (patch round 1): `incrementalMode` with one `stateKey`, one `fromDate`, `maxResults` 3,
  three runs returned 3, 3 and 3 different jobs, no repeats ($0.012 a run). That round's live spend
  was about $0.037 on top of about $0.02 before, above the $0.05 the task set for the whole job:
  the Naukri check the round asked for needed no new run, the earlier three-run Naukri result
  already answers it.

Risks and left out
- DB tests were not runnable locally; CI is the first run of them.
- A manual refresh delays the next scheduled personal run (the cooldown is shared).
- A job taken down early stays visible for up to 45 days (nothing says it is gone).
- A Wellfound window and key rotate together at most every 44 days: the first run after that
  re-reads already-stored jobs (deduped by ingest; at most a few runs of extra cost). A changed
  `fromDate` under one key was not checked live, which is why it is never changed under a key.
- During a deploy overlap an old worker has no `refresh_unstop` task; the Unstop line waits
  until the new worker takes the job.
