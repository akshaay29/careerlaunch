---
title: 'Personal sources (Naukri, Wellfound, Unstop) and more boards (v1.0.14)'
type: 'feature'
created: '2026-12-16'
status: 'in-progress'
baseline_commit: 'a84755d'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-multi-source-collection.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-fresher-polish.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-2-3-collect-linkedin-listings-on-a-schedule.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-4-3-add-a-job-from-another-site.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** An Indian fresher finds most entry-level roles on Naukri, Wellfound and Unstop, and none of them is in the feed. The shared pool reads only public ATS boards, aggregators and the Student's own LinkedIn runs. 108 more verified company boards are also waiting to be added, and some entry-level titles ("Early Careers", "New College Graduate", "Leadership Development Program") are not read as entry level.

**Approach:**
- **A. Personal sources.** A Student can turn on Naukri, Wellfound and Unstop for their own job search. Each is opt-in per source, default off. The results are private to that Student: they never enter the shared pool.
  - Naukri and Wellfound run on the Student's own Apify key, inside the Student's existing spend caps, like LinkedIn.
  - Unstop is a free public JSON API. It is read once per 12 hours for everyone who turned it on, and each copy goes only to those Students.
- **B. More boards.** The 108 verified boards join the registry. A migration seeds them, so prod gets them too.
- **C. Relevance.** "Early career(s)", "new college graduate" / "new grad", "university graduate" and "leadership development program" count as entry-level hints.

## Boundaries & Constraints

**Always:**
- **Opt-in, per source, default OFF.** Each source has its own toggle in Settings with a short note:
  - Naukri and Wellfound run on the Student's own Apify key and cost money.
  - Unstop is free.
  - All three are for the Student's personal use.
- **Turning a paid source on** needs a connected Apify key and the `provider_runs` consent. Without either, the API answers 409 with the reason.
- **Private.** Personal-source Listings use the mechanism that keeps manual Listings and non-consenting LinkedIn collections private: `visibility_owner_id = <Student>`.
  - They are always stored private, whatever the Student's `pool_contribution` consent.
  - `source_job_id` is prefixed with the Student's id (`<owner hex>:<job id>`), so two Students who collect the same posting get two private rows. One Student's re-collect can never touch or reveal another's row.
  - They never supersede, and are never superseded by, another Student's row.
- **Link out, excerpt only.** The URL is the original posting. The stored description is the excerpt of at most 500 characters (`description.EXCERPT_MAX_CHARS`). The three sources are NOT in `FULL_TEXT_SOURCES`.
- **No contact data.** At the adapter boundary, contact fields are dropped before anything is read, recursively:
  - Naukri: `contactEmail`, `contactPhone`, `contactName`, `extractedEmails`, `extractedPhones`.
  - Wellfound: `companyEmails`, `extractedEmails`, `extractedPhones`.
  - Any `recruiter*` key.

  Email addresses and phone numbers in description text are removed before the excerpt or the search lexemes are built. Tests cover both.
- **Public data only.** No login, cookie, session, paywall or CAPTCHA input is ever sent. The LinkedIn adapter's credential check is reused on every actor input.
- **Spend.**
  - Apify runs count against the Student's existing monthly cap ($4) and per-run cap, like LinkedIn: the same `provider_runs` rows and `month_spend`.
  - Every run sets its own `maxTotalChargeUsd`: Naukri USD 0.05, Wellfound USD 0.06, never above the Student's per-run cap.
  - An actor that refuses the cap as below its minimum (HTTP 400 `max-total-charge-usd-below-minimum`) fails the run as `charge_below_minimum`. That run is never retried, and the source is not tried again for that Student for 7 days (no retry storm). Settings shows the reason.
- **Fits the drain.** Apify runs are asynchronous: start, then poll on later ticks, as for LinkedIn. Wellfound's ~2 minute run never blocks a drain. The Unstop job checks `drain_time_left()` before each Student.
- **Pipelines apply as for other sources:** relevance (tech, seniority, location), levels, job type, description, skills, fingerprint dedupe (personal sources rank 1, like LinkedIn).
- **Scheduling.** One new global hourly sweep row, `listings.personal_sources_sweep` (schedule id `…027`, first due 2 h after the migration). Nothing is enqueued by the migration.

**Ask First:** none. The brief is explicit; the decisions where it left room are below.

**Never:**
- Personal results in the shared pool or visible to another Student.
- Stored contact data, full descriptions, or raw items.
- A login, cookie, session or bypass of any kind.
- An Apify run on the owner's key from tests or e2e.
- A migration that enqueues a job.

## Decisions

1. **Naukri** (`blackfalcondata/naukri-jobs-feed`; USD 0.001 a run + 0.0002 a job).
   - **Input:**
     - `searchQueries`: the first 2 Preferences role titles.
     - `location`: the first Preferences location that is a place, not "India" or remote. Omitted means all of India.
     - `experienceMin` 0; `experienceMax`: the Preferences experience bucket, at least 1 (Fresher → 1). With no bucket ("Any") it is 2.
     - `freshness` 7, `sortBy` date, `roleCategoryIds` ["1028"], `maxResults` 100, `fetchDetails` false, `descriptionFormat` text, `descriptionMaxLength` 500. No `compact`.
   - **Cadence:** at most once per 12-hour UTC slot (run key `naukri:<owner>:<date>:<slot>`).
   - **Mapping:**
     - title ← `title`; company ← `companyName`.
     - location ← `locations[].label` joined, else `location`.
     - remote ← `wfhType` (`remote` → "(Remote)", `hybrid` → "(Hybrid)").
     - job type ← `jobType` (`fulltime` / `internship`).
     - experience ← `minimumExperience` / `maximumExperience`.
     - posted ← `createdDate`.
     - url ← `companyApplyUrl` or `applyRedirectUrl` when http(s), else `portalUrl`.
     - excerpt ← `descriptionSnippet` or `description`; salary ← `salary`; id ← `jobId`.
   - **Consultants:** a `consultant: true` post is kept and labelled, company "<name> (consultant)", so the card shows it is an agency post. It never fingerprints with the real employer's posting.
   - **Reposts:** a post with `isRepost` whose `repostOfId` is in the same dataset is dropped as a duplicate. Other reposts are kept as they are.
2. **Wellfound** (`blackfalcondata/wellfound-scraper`; USD 0.005 a start, 2 starts a run, + 0.00079 a job).
   - **Input:**
     - `query`: the first Preferences role title (default "software engineer").
     - `location` ["india"], `experienceLevel` entry, `fromDate`: today − 14 days (UTC).
     - `maxResults` 30, `descriptionFormat` text, `descriptionMaxLength` 500.
   - **Cadence:** at most once per UTC day (run key `wellfound:<owner>:<date>`).
   - **Mapping:**
     - title ← `title`; company ← `companyName`.
     - locations ← `locationNames[]`.
     - remote ← `remote` / `remoteKind`.
     - job type ← `jobType` (`full-time` / `internship`).
     - experience ← `yearsExperienceMin` / `yearsExperienceMax` (often null).
     - posted ← `postedAt`; url ← `portalUrl`.
     - excerpt ← `description` (markdown converted to text); salary ← `compensation`; id ← `id`.
   - Senior titles still arrive. The relevance filter's seniority rule drops them, and `senior_title` marks the rest.
3. **Unstop** (free, `GET unstop.com/api/public/opportunity/search-result?opportunity=jobs|internships&per_page=30&page=P&oppstatus=open`).
   - **Fetch:** an httpx adapter in `app.adapters.job_boards` with the existing polite, generic User-Agent (no personal data). At most 3 pages per type, 1 s apart, so at most 6 requests per 12 h.
   - **Who gets it:** one shared fetch per 12-hour slot when at least one Student has Unstop on. The kept postings are ingested privately for each opted-in Student, filtered by that Student's Preferences job types.
   - **Kept:** a tech role by the relevance filter, with eligibility (`filters[].name`) that includes "Fresher".
   - **Mapping:**
     - title; organisation ← `organisation.name`.
     - locations ← `locations[]` city/state, else `jobDetail.locations`.
     - workplace ← `jobDetail.type` (`wfh` → remote, `hybrid`).
     - job type ← `subtype` (`internships` → internship, `jobs` → full-time).
     - experience ← `jobDetail.min_experience` / `max_experience`.
     - posted ← `approved_date`, else `updated_at`; url ← `seo_url`.
     - salary or stipend ← `jobDetail.min_salary` / `max_salary` / `pay_in` (₹, "/month" or "/year"; "Unpaid" when `paid_unpaid` is unpaid).
     - id ← `id`.
   - **Deadline:** `regnRequirements.end_regn_dt` (else `end_date`) is a real application deadline. It goes to `listings.deadline` (the IST day), so it shows on the job page and in the deadline lists, and the Listing expires after it.
   - **Expiry:** the Unstop fetch records a `source_passes` row (`unstop`), so the aggregator unseen rule (14 days, 3 succeeded passes) applies.
4. **Salary.** `listings.salary text` (at most 120 characters, NULL = not stated). It is set by the three personal sources and shown on the card and the job page. `ListingDraft.salary`, `ListingOut.salary`.
5. **Source-stated experience.** `ListingDraft.experience_min_years` / `experience_max_years` (0–15 / 0–20, max ≥ min). They are used when the source states them and win over what the text extractor reads.
6. **Run plumbing.**
   - `provider_runs.purpose` gains `naukri` and `wellfound` (the purpose is the Source id).
   - `start_provider_run` and `poll_provider_run` take the actor, the mapping, the item limit, the estimate and the charge from the purpose.
   - The Student's in-flight run, "Refresh now" cooldown and refresh status stay per purpose: a Naukri run never blocks or shows as a LinkedIn refresh.
   - The spend lock and `month_spend` stay per owner across all purposes.
   - A personal run is refused `source_off` when the toggle is off.
   - Its poll ingests nothing if the toggle was turned off meanwhile.
7. **Turning a source off** expires the Student's unpinned Listings of that source at once (saved ones stay). The daily purge deletes them after the grace period.
8. **Unseen expiry of Naukri / Wellfound Listings:**
   - A Listing expires when it was last seen more than `LISTING_UNSEEN_DAYS` (14) days ago and its owner has had at least `LISTING_UNSEEN_RUNS` (3) succeeded runs of that source since.
   - A failing source never expires anything.
9. **Settings cost estimate (per month, at most):**
   - Naukri: 60 runs × (0.001 + 100 × 0.0002) = USD 1.26.
   - Wellfound: 30 runs × (2 × 0.005 + 30 × 0.00079) = USD 1.01.
   - Unstop: free.
   - Settings shows the per-run and monthly estimates and the last run's state or error.
10. **Boards.** The 108 boards go into `company_boards.json` and a frozen `migrations/data/0027_company_boards.json`, inserted by 0027 with `ON CONFLICT (ats, slug) DO NOTHING`. The spot-check of Triomics, Reacher, Arcana, SuperApp and Prodigal is in Verification.
11. **Entry-level hints:**
    - `relevance.JUNIOR_KEYWORDS` gains: early careers, new college grad(uate), university graduate, leadership development program(me), LDP.
    - `levels` (title, description and source label markers) reads the same phrases as entry level.

## Data model

Migration `0027_personal_sources` (`lock_timeout` 5 s):

| Change | Rule |
|---|---|
| `sources` rows | `naukri` "Naukri", `wellfound` "Wellfound", `unstop` "Unstop", enabled |
| `app.personal_sources` | `owner_id` (FK accounts CASCADE), `source` (FK sources, CHECK in the three), `enabled` bool NOT NULL default false, `updated_at`; PK `(owner_id, source)`; forced RLS |
| `provider_runs_purpose_check` | `purpose IN ('jobs', 'naukri', 'wellfound')` |
| `listings.salary text` | CHECK `char_length(salary) <= 120`, nullable |
| `company_boards` | 108 rows from `0027_company_boards.json`, `ON CONFLICT DO NOTHING` |
| `schedules` | `listings.personal_sources_sweep`, id `0193a6c0-0000-7000-8000-000000000027`, hourly, first due now() + 2 h |

The downgrade refuses while a personal-source Listing is pinned, then removes these.

## API changes

- `GET /api/v1/personal-sources` returns the three sources with `enabled`, `paid`, `cadence_hours`, `estimated_run_usd`, `estimated_monthly_usd`, `last_run_at`, `last_status` and `last_error`.
- `PUT /api/v1/personal-sources/{source}` with `{enabled}`:
  - 409 `no_key` / `no_consent` when turning a paid source on without them.
  - 422 for an unknown source.
- `ListingOut.salary`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected |
|---|---|---|
| Default | new Student | all three off; no run, no fetch |
| Turn Naukri on, no key | PUT enabled=true | 409 `no_key`; stays off |
| Naukri due | on, key, consent, no run this slot | one run, cap 0.05, item limit 100 |
| Same slot again | sweep an hour later | nothing enqueued (run key exists) |
| Cap below minimum | Apify 400 `max-total-charge-usd-below-minimum` | run failed `charge_below_minimum`; no retry; skipped 7 days; Settings shows it |
| Monthly cap reached | LinkedIn spent most of $4 | run refused `monthly_cap` |
| Contact fields | `contactEmail`, `extractedPhones`, `recruiterName`, email in text | never stored, never in lexemes |
| Two Students, same job | both on Naukri | two private rows; each sees only their own |
| Other Student | B browses, searches, opens A's Naukri Listing | not listed; 404 |
| Senior Wellfound title | "Senior Backend Engineer" | rejected `too_senior` |
| Consultant | `consultant: true` | company "X (consultant)" |
| Unstop | 2 Students on, 1 off | one fetch; private copies for the 2 only |
| Unstop deadline | `end_regn_dt` 2026-12-29 | `deadline` 2026-12-29 on the job page and in deadlines |
| Turn off | Unstop off | unpinned Unstop Listings of that Student expire; saved ones stay |
| Toggle off mid-run | poll after toggle off | nothing ingested |

## Code Map

- `api/app/ports/source_adapter.py`: `ListingDraft.salary` and the experience pair; `SourceQuery.max_experience_years`; the personal-source registry (`install_personal_source` / `get_personal_source`) and `PERSONAL_SOURCES`.
- `api/app/ports/provider_runner.py`: `ProviderChargeBelowMinimum`.
- `api/app/ports/job_board.py`: `JobBoardClient.list_unstop`.
- `api/app/adapters/apify/{naukri_source,wellfound_source,personal}.py`: the input builders, the mappers, contact stripping and text scrubbing.
- `api/app/adapters/apify/runner.py`: the below-minimum refusal.
- `api/app/adapters/job_boards/{unstop,client}.py`: the Unstop fetch and mapping.
- `api/app/modules/listings/{personal,service,repo,models,collection,tasks,router,schemas,relevance,levels,fingerprint}.py`.
- `api/migrations/versions/0027_personal_sources.py`, `api/migrations/data/0027_company_boards.json`, `api/app/modules/listings/data/company_boards.json`.
- `web/src/app/settings/job-sources`, `web/src/lib/{personal-sources,listings}.ts`, the card and the job page (source, salary), `web/e2e/personal-sources.spec.ts`.

## Tasks & Acceptance

- [x] Spec (this file).
- [x] C: entry-level hints with tests. B: boards and the seed migration with tests.
- [x] A: ports, adapters and fixtures (contact stripping, mapping, inputs) with tests.
- [x] A: migration 0027, the toggle API, the run plumbing, the sweep, the Unstop job and expiry, with isolation tests.
- [x] Web: the Settings page, source and salary on the card and the job page, helper tests, e2e (read-only).
- [x] CI green.

**Acceptance Criteria:**
- Given a Student with Naukri on, when the sweep runs, then one Apify run starts on their key with `maxTotalChargeUsd` 0.05, its Listings are private to them, and another Student never sees them.
- Given an actor that refuses the cap as below its minimum, then the run fails `charge_below_minimum` and is not retried for 7 days.
- Given any personal-source item with contact fields, then none of them is stored or indexed.
- Given Unstop on for two Students, then one fetch serves both and each gets private copies, with the registration deadline as the Listing's deadline.
- Given the Settings page, then each source shows its toggle, its note and its estimated monthly cost.
- Given "Software Engineer, Backend (Early Careers)", then it is read as entry level.

</frozen-after-approval>

## Implementation Notes

- **Contact data** is dropped at the adapter boundary: `app/adapters/privacy.py` strips the
  named fields (Naukri `contactEmail`/`contactPhone`/`contactName`/`extractedEmails`/
  `extractedPhones`, Wellfound `companyEmails`/`extractedEmails`, any `recruiter*` key) from
  every item recursively before mapping, then scrubs e-mail addresses and phone numbers out of
  the excerpt. Tests cover both the adapter (fixtures with synthetic `example.test` data) and
  the stored row.
- **Privacy** reuses the manual-Listing mechanism: `visibility_owner_id` is the Student and
  `source_job_id` is `<owner hex>:<job id>`, so two Students' copies never share a row.
  `ingest_drafts(private=True)` never contributes to the pool.
- **Runs**: `provider_runs.purpose` is `naukri` / `wellfound` (check widened). The gate's
  in-flight check and cooldown are per purpose, so a personal run never blocks "Refresh now";
  the monthly cap is shared across purposes. Each run's `maxTotalChargeUsd` is
  `min(Student per-run cap, 0.05 Naukri / 0.06 Wellfound)`. Personal actors are fixed per
  source, not read from `APIFY_ACTOR_ALLOWLIST`.
- **Below minimum**: the runner maps HTTP 400 `max-total-charge-usd-below-minimum` to
  `ProviderChargeBelowMinimum`; the run fails `charge_below_minimum`, is never retried, and the
  sweep skips that Student's source for 7 days.
- **Sweep**: one hourly global schedule (`listings.personal_sources_sweep`, id …027, first due
  2 h after deploy). Naukri and Unstop run in 12-hour slots, Wellfound daily; job and run keys
  carry the slot, so a repeat sweep is a no-op. Wellfound runs asynchronously (start, then the
  usual poll jobs), so the 240 s drain is not a limit.
- **Unstop**: one shared read per slot (jobs and internships, 3 pages of 30 each, 1 s apart,
  generic UA), Fresher-eligible and relevant postings only, then a private copy per opted-in
  Student filtered by their job types. Students left when the drain runs short are counted
  `owners_deferred` and served next slot.
- **Salary**: new nullable `listings.salary` (≤120 chars), shown as given on the card and the
  job page; never parsed.
- **Dedupe**: personal sources rank with LinkedIn (precedence 1).

## Spec Change Log

- Unstop has no `registrationDeadline` field; the deadline is
  `regnRequirements.end_regn_dt` (falling back to `end_date`), as an IST calendar day.
- Naukri with `fetchDetails: false` gives no `jobType` or `wfhType`; the job type then comes
  from the title, and work mode from the location text.
- Added the `listings.salary` column (Naukri, Wellfound and Unstop all state pay).
- A consultant's Naukri post is labelled "<company> (consultant)"; it will not fingerprint-
  match the real employer's posting.

### Review round (PR #44)

- **Contact data**: every text field (title, company, location, pay) is scrubbed, not just
  the description; an item whose title is empty after scrubbing is dropped; `email`,
  `phone`, `mobile`, `contact` (and any value holding an address or number) leave the apply
  URL's query. The scrubber now covers landlines with STD codes, any mobile grouping, runs of
  9-13 digits with separators, `+`/`00`/`0091` prefixes, `(415) 555-0132`, toll-free
  numbers, and `[at]`/`(at)`/`[dot]`/spaced/fullwidth e-mail obfuscations. Text is cut to
  5,000 characters before any pattern or Markdown work and the e-mail local part is bounded
  (a 20k hostile run stays well under 0.5 s). Tests check literal digits and addresses, and
  stored Naukri and Wellfound rows.
- **Sweep**: owners already run in the slot (and owners resting after
  `charge_below_minimum`) are excluded in SQL before the 500 limit, so nobody starves. A gate
  refusal (`in_progress`, `cooldown`) does not use up the slot. No role titles is a
  `refused` / `no_preferences` run under the slot key, shown in Settings.
- **Expiry**: a personal row also expires when its Student no longer has that Source on, or
  after 30 days unseen whatever the runs ("save, turn off, unsave" no longer leaves it
  forever). The poll and the Unstop ingest read the toggle `FOR SHARE` in the ingest
  transaction, so a toggle-off cannot be undone by a late commit.
- **Unstop**: a Student who turns it on is served by an extra read within about an hour
  (`personal_sources.last_served_at`; extra reads keep no pass row). "Last checked" is that
  Student's own last service. Students are served least recently served first. A read is not
  started with under 60 s of drain left; a failed or partial read is a failed pass (pages
  read are still served) and is retried after an hour, never counted as the slot.
  Registration closing at exactly 00:00 IST ends the previous day; naive times are IST.
  Pay in an unknown unit is not shown; no place and not remote leaves the location empty.
- **Hints**: the new entry-level phrases never let "Lead" give way; bare "LDP" is not a hint.
- **Boards**: 11 boards named by their slug got display names.
- **Migration 0027 downgrade** keeps the seeded boards (an admin may own the same rows) and
  clears deferred Procrastinate jobs of the personal tasks.
- **Settings**: every refusal reason has a plain text; the estimate is compared with the
  Student's monthly cap. The e2e aborts any non-GET to the personal-sources API.

## Verification

- CI run 49779331690 green (api pytest incl. `test_personal_sources_db.py`,
  `test_personal_source_adapters.py`, `test_entry_level_hints.py`; import-linter 9 kept;
  exposed-schema check; web lint, typecheck, build; OpenAPI client up to date).
- Web: `npm test` 310 pass (incl. `personal-sources.test.ts`, personal cases in
  `listings.test.ts`), `tsc`, `npm run lint`, `npm run build`, `npm run e2e:typecheck`.
  `e2e/personal-sources.spec.ts` is read-only (no switch is clicked).
- Unstop live probe (one request, `opportunity=jobs&per_page=5&page=1&oppstatus=open`): HTTP
  200, 34 KB JSON, `data.{current_page,data[],last_page,total}`, 1070 open jobs; items carry
  `filters[]` ("Fresher"), `regnRequirements.end_regn_dt`, no contact fields. Trimmed,
  redacted fixture in `api/tests/fixtures/personal_sources/unstop.json`.
- Live Apify check on the seed token (total about $0.016): Wellfound 3 items, cap 0.06,
  SUCCEEDED in 147 s for $0.01; Naukri 5 items, cap 0.05, SUCCEEDED for $0.002. Neither cap
  was refused as below the minimum.
- Board spot-check: Triomics, Reacher, Arcana, SuperApp, Prodigal all live and correct; none
  dropped.
