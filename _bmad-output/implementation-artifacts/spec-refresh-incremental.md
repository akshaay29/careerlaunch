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

(filled in as the work lands)

## Spec Change Log

(filled in as the work lands)

## Verification

(filled in as the work lands)
