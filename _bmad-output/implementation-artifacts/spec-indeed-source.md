---
title: 'Indeed India as a personal source (v1.0.16)'
type: 'feature'
created: '2026-12-17'
status: 'in-progress'
baseline_commit: '32543bb'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-personal-sources.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-refresh-incremental.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Indeed India lists many entry-level tech roles that are in none of the feed's sources.

**Approach:** Indeed becomes a fourth personal source, built exactly like Naukri and Wellfound (spec-personal-sources, spec-refresh-incremental): opt-in per Student, default off, on the Student's own Apify key inside their caps, results private to that Student, a daily run, and part of "Refresh now". Two things are specific to Indeed: its actor has no incremental state, so "only new jobs" comes from `datePosted` windows measured from the Student's last succeeded run; and its postings state pay, which is often very low, so the card shows the pay and a neutral "low pay" flag (and a "bond" note when the text mentions a service bond).

## Boundaries & Constraints

**Always (the personal-source rules, unchanged):**
- Opt-in per Student, default OFF, its own toggle with a cost note. Turning it on needs the Apify key and the `provider_runs` consent (409 `no_key` / `no_consent`).
- Private: `visibility_owner_id` = the Student, `source_job_id` = `<owner hex>:<job key>`. Never in the shared pool; never visible to another Student.
- Link out, excerpt of at most 500 characters. Indeed is NOT in `FULL_TEXT_SOURCES`.
- No contact data: contact fields are dropped at the adapter boundary (recursively) and every text field is scrubbed (shared `app.adapters.privacy`).
- Public data only: no login, cookie, CAPTCHA or paywall input; the LinkedIn credential check runs on every actor input.
- Spend through the one path `service.start_provider_run`: the Student's per-run and monthly caps, `maxTotalChargeUsd` 0.05 (never above the Student's per-run cap), `max-total-charge-usd-below-minimum` handled as `charge_below_minimum` (never retried, rests 7 days).
- Cadence once a day (run key `indeed:<owner>:<date>`). "Refresh now" includes Indeed: plan line, 2 h manual cooldown, status line.
- Relevance (tech, seniority, India or remote) applies; expiry by age (posted over 45 days ago, or no date and unseen for 30 days), a Student's turn-off expires their rows.
- Dedupe precedence 1 (with LinkedIn and the other personal sources). About 1 in 5 rows link to the company's career page and may duplicate the career-site collector: the existing dedupe handles it.
- At most one Indeed run in flight per Student (the existing per-purpose gate). A "Refresh now" click starts at most four Apify runs (LinkedIn, Naukri, Wellfound, Indeed), under the free plan's five.

**Never:**
- Indeed rows in the shared pool, stored contact data, full descriptions, raw items, a login or bypass, an Apify run on the owner's key from tests, a migration that enqueues a job or backfills.
- Judging an employer or a student's choice: the pay and bond notes are factual and neutral.

## Decisions

1. **Actor** `valig/indeed-jobs-scraper` (PAY_PER_EVENT: USD 0.001 an actor start, 0.0001 a result; about 4 s a run). Input (read from the actor's latest build, 0.0.18): `country`, `title`, `location`, `limit` (1-1000), `datePosted` (`""`, `1`, `3`, `7`, `14`). It has **no** `incrementalMode` / `stateKey`, no job-type or experience filter.
2. **Input:**
   - `country` "in"; `location` = the first Preferences place (not "India"/remote), else "" (all India).
   - `limit` 100 (`maxResults` never lowered); worst case USD 0.001 + 100 x 0.0001 = 0.011 a run, so about USD 0.33 a month at a daily run.
   - `title`: **one** boolean query (the actor takes one `title`), built from the Student's role titles, **at most three terms**, joined with ` OR ` (checked live: Indeed's search honours it, and the three terms each return their own roles):
     - fresher (experience bucket Any, 0 or 1): `fresher "<title 1>"`, `fresher "<title 2>"`, `"<title 1> intern"` (the intern term is left out when the title already says intern, trainee or fresher; with a single title the terms are `fresher "<t>"`, `"<t> intern"`);
     - experience bucket 2 or 3 years: the plain quoted titles (up to three).
     - Quotes, parentheses and the words AND/OR/NOT inside a title are removed, and a title is cut at 60 characters, so a title can never change the query's shape. No role title: the run is not built (`bad_input`; the gate already refuses `no_preferences` first).
   - `datePosted` from the window (decision 3).
3. **Only new jobs, by window.** No actor state exists, so a run asks for the smallest `datePosted` bucket (1, 3, 7 or 14 days) that covers the time since the **start of the Student's last succeeded Indeed run** plus one hour (never above 14; 7 when there is no earlier succeeded run since `enabled_since`, or when the last run's search (role titles, places, experience bucket, job types) differs from this one). A daily run therefore asks for 1 day when the last run was 23 hours or less ago, else 3. Repeats inside the window are deduped by ingest (an upsert moves `last_seen_at`; no second row). The window start is stored on the run (`provider_runs.window_from`). A failed run changes nothing: the next window is measured from the last SUCCEEDED run, so nothing is skipped.
   - **Visible misses.** A run that returns exactly its `limit` records `hit_limit`; Settings says "The last run reached its limit of 100 jobs; some may be missing. Refresh now or narrow your role titles." (Indeed has no state to continue from, unlike Naukri and Wellfound.)
4. **Mapping** (verified on live runs, 2026-12-16/17):
   - id ← `key`; title ← `title`; excerpt ← `description.text` (scrubbed, cut to 500 characters by the shared excerpt path); posted ← `datePublished` (sane dates only: not before 2000, not more than a day ahead; garbage reads as none).
   - **Company** ← `employer.name`; null or blank gives **"Company not shown"** (the row is kept: such rows are common and often real). Private rows never fingerprint-merge with each other, and no pool copy carries that label, so it cannot hide a real job.
   - **Link** ← `jobUrl` when it is an http(s) URL on a host other than indeed.com (the company's own careers page: "Apply on company site"), else `url` (the https `viewjob` page; `jobUrl` for the other rows is an http redirect). Contact query parameters are dropped as for the other sources.
   - **Location.** `location.city` is empty in practice. The place is, in order: the text after "Location:" in the description when it names a place (`Ahmedabad, Gujarat, India`, `Pune, Maharashtra (On-site)`; label noise such as "In person", "Remote", empty, or a sentence is not a place); else `city` when set (it carries "Remote" for remote jobs); else the **admin3 code** mapped to a city (`HYD` Hyderabad, `BLR` Bengaluru, `BOM` Mumbai, `MAA` Chennai, `PNQ` Pune, `DEL` Delhi, ...; a table of the Indian codes seen); else the state of **admin1 code** (`MH` Maharashtra, ...); else "India". A remote job (`city` "Remote" or "Remote" in the type/attributes) says "Remote" (and "India" when no place is known).
   - **Job type** ← the `jobTypes` **labels** (never the codes): "Internship" gives internship (also when "Fresher" is not there), "Full-time" / "Permanent" full time, "Contractual / Temporary" contract; the title's intern/trainee words keep the shared inference.
   - **Experience** is no field: parsed from `Experience: 0-1 years` / `Experience: Fresher (0 to 1 Year)` / `Experience: 1-3 Years` / `Experience: 6 months` in the description; else the "Fresher" job-type label gives 0 to 1; else not stated (the shared text extractor then reads the description).
   - **Pay** ← `baseSalary` `{min, max, unitOfWork, currencyCode}` shown as given: `₹18,000 - ₹25,000 a month` (MONTH), `₹2.4 - 2.7 lakh a year` (YEAR; lakh from 100,000, crore from 10,000,000), `₹5,000 - ₹7,000 a day` (DAY), one-sided as `from ₹x` / `up to ₹x`, nothing when both are null or the currency is not INR (then no number is guessed).
   - `expired: true` rows are dropped. `isRepost` rows are kept (Indeed re-lists the same posting under the same key).
5. **Pay and bond notes (neutral, factual).** One new nullable column, `listings.flags text[]` (CHECK `flags <@ ARRAY['low_pay','bond']`), computed at ingest from the draft (`ListingDraft.flags`) and returned as `ListingOut.flags` (a list, empty by default). Only Indeed sets it today.
   - `low_pay`: the top of the stated range (the minimum when only that is stated), converted to a month, is under INR 10,000: MONTH as is, YEAR / 12, DAY x 26, HOUR x 208; any other unit, a non-INR currency or no figure gives no flag. The card and job page show "Low pay: under ₹10,000 a month" beside the pay.
   - `bond`: the description mentions a service bond or agreement ("service bond", "bond period", "bond of", "employment bond", "service agreement", "<n> year bond"). The card and job page show "Mentions a service bond: check the terms".
   - Both notes are neutral and never tell the Student not to apply. A refresh replaces the flags (every Indeed scrape carries the whole text).
6. **Wiring.** `INDEED_SOURCE = "indeed"`; `PERSONAL_SOURCES = (naukri, wellfound, indeed, unstop)`; `APIFY_PERSONAL_SOURCES = (naukri, wellfound, indeed)` (so the purpose, the sweep, "Refresh now", the plan, the status and age-based expiry all cover it); `PersonalSpec` for Indeed: daily, `max_items` 100, `max_charge_usd` 0.05, `start_usd` 0.001, `item_usd` 0.0001, task `listings.collect_indeed`; the click order is LinkedIn, Naukri, Wellfound, Indeed, Unstop. Dedupe precedence 1.
7. **Migration 0030_indeed_source** (`down_revision` `0029_apify_key_pool`, K1's): the `sources` row `indeed` "Indeed", the `personal_sources_source_check` and `provider_runs_purpose_check` widened, `listings.flags text[]` (nullable, with its CHECK; metadata-only). The sweep schedule row already exists (0027) and the sweep is generic: nothing else is scheduled and nothing is enqueued or backfilled. Downgrade: refuses while a pinned Indeed Listing exists; clears the Indeed task's outbox and deferred jobs, runs, passes, Listings and the source row; restores the checks and drops the columns.
8. **Cost copy:** "at most about $0.01 a run, once a day, at most about $0.33 a month" (the shared note), plus a one-line Indeed note: "Indeed's own date filter has no memory, so a run re-reads the last day or three; it is capped at 100 jobs a run."
9. **Web:** the Settings row, the card and job page "via Indeed · only you see this", the pay with the low-pay and bond notes, the link label "Apply on Indeed" or "Apply on company site" (the existing host rule), the Refresh plan copy where it names sources; the generated client is regenerated.

## Data model

| Change | Rule |
|---|---|
| `sources` | `indeed` "Indeed", enabled |
| `personal_sources_source_check` | adds `indeed` |
| `provider_runs_purpose_check` | `('jobs','naukri','wellfound','unstop','indeed')` |
| `listings.flags` | `text[]`, nullable, CHECK `flags <@ ARRAY['low_pay','bond']` |

## API changes

- `GET /api/v1/personal-sources` lists four sources; `PUT /api/v1/personal-sources/indeed` follows the Naukri rules (409 `no_key` / `no_consent`).
- `ListingOut.flags: list[str]` (`low_pay`, `bond`).
- `PersonalSourceId`, `RefreshSourceId` gain `indeed`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected |
|---|---|---|
| Default | new Student | Indeed off; no run |
| Turn on, no key | PUT enabled | 409 `no_key` |
| Due | on, key, consent | one run, cap 0.05, `limit` 100, `datePosted` 7 on the first run |
| Daily, 24 h later | last succeeded run 24 h ago | `datePosted` 3 (1 when 23 h or less) |
| After a failed run | last run failed, last success 48 h ago | measured from the last success: `datePosted` 3 |
| Changed role titles | titles differ from the last run's | a new 7-day window |
| No employer | `employer` null | company "Company not shown" |
| Company career link | `jobUrl` on another host | url = that link; "Apply on company site" |
| Empty city | `city` "", `admin3Code` "HYD" | location "Hyderabad" |
| Location in the text | "Location: Ahmedabad, Gujarat, India" | location "Ahmedabad, Gujarat, India" |
| Pay per month | 18000-25000 MONTH | "₹18,000 - ₹25,000 a month", not low |
| Low pay | 5000-7000 MONTH | flag `low_pay`; 5000-7000 DAY is not low (7,000 x 26) |
| Pay per year | 240000-270000 YEAR | "₹2.4 - 2.7 lakh a year"; monthly 22,500, not low |
| No pay | min and max null | no pay shown |
| Bond | "6 months service bond" | flag `bond`, shown |
| Expired / garbage date | `expired` true / `datePublished` "x" | dropped / posted none |
| Contact data | an e-mail or number in the text, a `recruiter*` key | never stored, never indexed |
| Two Students, same job | both on | two private rows, each sees its own |
| Toggle off | off | unpinned rows expire |

## Code Map

- `api/app/ports/source_adapter.py`; `api/app/adapters/apify/indeed_source.py` (new), `personal_sources.py` (`_PersonalSource` takes its title limit from the class), `__init__.py`; `adapters/privacy.py`.
- `api/app/modules/listings/{personal,service,repo,tasks,fingerprint,models,schemas,router}.py`, `app/main.py`.
- `api/migrations/versions/0030_indeed_source.py`.
- `web/src/lib/{personal-sources,listings,refresh}.ts`, `web/src/components/listings/*` (card, job page, manager), the settings pages, `web/e2e/personal-sources.spec.ts`, the generated client.

## Tasks & Acceptance

- [ ] Spec (this file).
- [ ] Adapter, fixtures, pure tests (mapping, city, pay, flags, window, query).
- [ ] Backend wiring, migration 0030, DB tests (toggle 409s, sweep, Refresh now, private rows, isolation, expiry, window rotation, migration round trip).
- [ ] Web: Settings row, card and job page, helpers, tests, read-only e2e, client regenerated.
- [ ] CI green.

**Acceptance Criteria:**
- Given a Student with Indeed on, when the sweep runs, one Apify run starts on their key with `maxTotalChargeUsd` 0.05, its Listings are private to them, and another Student never sees them.
- Given a run 24 hours after the last one, then it asks for `datePosted` 3; after 23 hours, 1.
- Given an item with no employer, an empty city and a pay of INR 5,000 a month, then the Listing reads "Company not shown", a place from the codes, the pay and a low-pay flag.
- Given contact data anywhere in an item, then none of it is stored or indexed.
- Given "Refresh now" with Indeed on, then it is in the plan, the click and the status like Naukri.

</frozen-after-approval>

## Implementation Notes

- The adapter is `app/adapters/apify/indeed_source.py` (input, mapping, place, pay, notes); `_PersonalSource` takes its title limit from `max_titles`. Everything else rides the generic `APIFY_PERSONAL_SOURCES` plumbing: purpose, sweep, Refresh now plan and status, age-based expiry, `charge_below_minimum`.
- **Window** (`personal.indeed_since`, `indeed_signature`): the smallest `datePosted` bucket reaching back to the start of the last SUCCEEDED run plus one hour of overlap, rounded up to whole days (a run 23 hours after the last asks for 1 day, 25 hours after asks for 3); a week when there is no earlier run since `enabled_since` or the search (first three titles, places, experience bucket, job types, folded) changed. It is stored as `provider_runs.window_from`.
- **City**: the description's "Location:" line when it names an Indian city, state or India (own place list: adapters may not import `app.modules`), else the admin3 code table plus the admin1 state ("Hyderabad, Telangana"), else the state ("Maharashtra, India"), else "India". "Remote" and "Hybrid" come first.
- **Flags**: `listings.flags text[]` with `low_pay` (top of the stated pay, per month, under INR 10,000; DAY x 26, HOUR x 208, YEAR / 12) and `bond` (regex over the description). Shown as two neutral lines under the pay on the card and the job page (`flagNotes` in `web/src/lib/listings.ts`).
- **Job type** from the `jobTypes` labels; a posting offering both Full-time and Internship is left untyped so the title decides and a job-type preference does not drop it.
- Migration 0030 is chained after 0028 on this branch so that CI can run; the integrator re-points `down_revision` to `0029_apify_key_pool` after K1's merge (and the migration test `HEAD` is already `0030_indeed_source`).

## Spec Change Log

- 2026-12-17: `ListingDraft.flags` and `listings.flags` replaced the planned `salary_monthly_max` / `bond` pair (one column, extensible, no number to keep in step with the pay text).
- 2026-12-17: the "Location:" line may start with a bullet (found on the live check); stripped.

## Verification

- Pure: `tests/test_indeed_source.py` (136 cases: query shape and hostile titles, the date buckets, every mapping rule on the redacted live fixture and synthetic items, contact data, windows) and the existing adapter tests (281 pass together). `uv run lint-imports`: 9 kept. DB tests (`tests/test_indeed_db.py`: toggles and 409s, sweep, private rows, isolation, windows, Refresh now, expiry, migration 0030 round trip and constraints) run in CI only (no Docker locally).
- Web: `npm test` 323 pass, `tsc --noEmit`, `npm run lint`, `npm run build`, `npm run e2e:typecheck`; `npm run gen:api` committed. The e2e addition only reads (the Indeed row in the personal-sources API and page; no toggle, no run).
- Live (SEED token, never printed, about USD 0.007 in all): the OR query returned a mix of the three terms ("fresher" shape returned interns, trainees and juniors); `datePosted` 1 returned only postings of the last day, 3 of the last three; a run built by the adapter itself (limit 10, location Hyderabad, window 1) SUCCEEDED at USD 0.001, 10 items all mapped. Risk seen: with a place set, Indeed pads a thin window with unrelated roles (call centre, data entry); the relevance filter drops them, but a placed search may return fewer useful rows than the unplaced probe.

## Risks

- Indeed has no state: a run that returns exactly 100 may have missed jobs (flagged in Settings; "Refresh now" or narrower titles).
- Migration chain: see above.
