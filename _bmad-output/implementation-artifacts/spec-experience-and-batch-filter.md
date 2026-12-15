---
title: 'Experience-level and graduation-batch filter'
type: 'feature'
created: '2026-12-15'
status: 'in-progress'
baseline_commit: '6b49660'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-1-7-set-my-preferences.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-3-1-deterministic-match-score-with-a-breakdown.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-3-3-my-ranked-feed.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-multi-source-collection.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A fresher opens the feed and sees "Software Engineer" Listings that ask for 3 years of experience, and campus roles open only to the 2025 batch when they graduate in 2026. The relevance filter already drops titles that say "Senior", but most over-level Listings say nothing in the title. Nothing tells the Student which Listings they can actually apply to.

**Approach:**
- Read the required years of experience and the eligible graduation batches out of every Listing's title and description when it is collected, and store them on the Listing.
- Let the Student say how much experience they have (a bucket) and when they graduate (the existing `batch_year`), saved in Preferences.
- Filter the feed by both (Preferences by default, the filter bar overrides per session), badge the cards, and rank over-level Listings lower in the Match Score even when the filter is off.

## Boundaries & Constraints

**Always:**
- **Extraction is deterministic and local:** regular expressions over the title, the description and the source's own seniority label. No LLM, no network.
- **The description is still never stored or logged (AD-7).** Only the extracted numbers are kept.
- **Unknown stays unknown.** A Listing that states nothing keeps NULLs. It is shown by default with an "Experience not stated" tag; only an explicit toggle hides it. A Listing with no batch information is never hidden by the batch filter.
- **The relevance filter is unchanged.** Its senior-title rejection stays exactly as it is.
- **Every source computes the fields on ingest:** LinkedIn (both actors), the five ATS boards, the three aggregators and manual Listings.
- **The Match Score penalty is modest and explained** in the breakdown, and a Preferences change still re-scores (the existing `PreferencesChanged` path).
- **Backfill fits Render's free tier:** a batched, resumable job that ends well inside the 240 s drain, in small memory.

**Ask First:** none. The user decided the points below up front.

**Never:**
- No writes to the prod database outside a deploy's migration and jobs.
- No Apify runs.
- No hard exclusion by the Match Score: the penalty only ranks lower.

## Decisions (from the user, 2026-12-15)

1. **Extract experience from every Listing:** `experience_min_years` and `experience_max_years`, nullable small ints. Phrasings handled are listed under Extraction rules. Years that do not describe required experience are ignored. When several ranges appear, the role's requirement wins (see "Several ranges"). LinkedIn's seniority label is a fallback signal only.
2. **Bucket filters, not an exact number:** Fresher (0), Up to 1 yr, Up to 2 yrs, Up to 3 yrs, Any (the default, no filter). A Listing matches bucket N when `experience_min_years <= N`. So Fresher shows "0-2 years" jobs but not "1-3 years" jobs.
3. **Jobs that state no experience are shown by default** with an "Experience not stated" tag. The toggle "Hide jobs that don't state experience" hides them.
4. **Badges** on feed cards, the listing detail and the dashboard's top-match cards: "Freshers welcome", "0–2 yrs", "2+ yrs" and so on.
5. **Graduation batch:** `eligible_batches`, a nullable small-int array on Listings. The Student sets one graduation year (optional). With the batch filter on, a Listing whose batches exclude that year is hidden and a Listing with no batch info is kept. Badge: "2025–26 batch".
6. **Saved in Preferences:** experience bucket, hide-unstated toggle, graduation year and batch-filter toggle, on the onboarding preferences step and Settings > Preferences. The feed applies them by default; the filter bar overrides them per session through URL params.
7. **Match Score:** a Listing above the Student's bucket, or whose batches exclude the Student's year, ranks lower even with the filter off, with the reason in the breakdown.
8. **Collection computes the fields on ingest** for every source.

## Data model

`app.listings` (migration `0023_experience_batch`):

| Column | Type and rule |
|---|---|
| `experience_min_years` | `smallint` NULL, 0–30 |
| `experience_max_years` | `smallint` NULL, 0–30, `>= experience_min_years`, and only with a min (`max IS NULL OR min IS NOT NULL`) |
| `eligible_batches` | `smallint[]` NULL: never empty (NULL = no info), 1–10 distinct years, each 2000–2100, sorted |

`app.preferences`:

| Column | Type and rule |
|---|---|
| `experience_max_years` | `smallint` NULL, 0–3. NULL is "Any" (no filter, no penalty) |
| `hide_unstated_experience` | `boolean NOT NULL DEFAULT false` |
| `batch_filter` | `boolean NOT NULL DEFAULT false` |
| `batch_year` | existing (0008): the graduation year, 2000–2100, NULL = not stated |

No new index: the feed filters run on the Student's own `match_scores` join (at most the candidate cap), never on the whole table.

## Extraction rules (`app/modules/listings/levels.py`)

One pure function, `extract(title, description, *, seniority="", job_type=None) -> Levels`, plus `extract_from_lexemes` for the backfill (below). Text is read as sentences: the title is its own sentence, and a match never crosses a sentence boundary (`.`, `;`, `!`, `?`, a newline or a bullet).

### Experience

**Numeric phrases** (`yr`, `yrs`, `year`, `years`, `yoe`; digits or the words one to ten; `-`, `–`, `—` or `to` between a range):

| Phrase | Result |
|---|---|
| "0-2 years", "0 to 2 yrs", "1–3 yrs of experience" | (0, 2), (0, 2), (1, 3) |
| "2+ years", "2 years or more", "2 years and above" | (2, None) |
| "at least 3 years", "minimum 1 year", "min. 2 yrs", "more than 2 years" | (3, None), (1, None), (2, None), (2, None) |
| "3 years of professional experience" | (3, None) |
| "up to 2 years", "less than 2 years", "0 years" | (0, 2), (0, 2), (0, None) |
| "6 months of experience", "6-12 months" | (0, None), (0, 1) |
| "Experience: 2-4 years", "Exp - 3 yrs" | (2, 4), (3, None) |

A number counts only when it is **tied to experience**, one of:
- within six words after the years: experience, exp, expertise, yoe, professional, industry, hands-on, relevant, work(ing) history ("3 years of professional experience");
- within six words before the number: experience or exp ("Experience: 2-4 years", "work experience of 2 years");
- "years in/as" followed within four words by a role or field word ("2+ years in software development", "3 years as a backend engineer").

**False positives ignored:**
- Words right after the years that make it something else: ago, old, contract, bond, agreement, commitment, warranty, program(me), degree, course, plan, roadmap, anniversary, history, journey, "of growth", "of operations", "of excellence", "of service".
- Company context earlier in the sentence: founded, established, since, "in business", "we have", "we've", "track record", "has been", "for over", "trusted by".
- Implausible numbers: a minimum over 15 or a maximum over 20.
- Ordinals ("3rd year students") and decimals in version numbers never match (the number must end at a word boundary before the unit).
- "Final year", "pre-final year": no number, no match.

**Zero markers** (minimum 0):
- *Strong* (win over a numeric minimum; a numeric maximum is kept): an intern, internship, trainee, apprentice or fresher title; "freshers welcome / can apply / eligible", any positive "fresher(s)"; "no (prior) experience required / needed"; "experience: not required / none / nil".
- *Weak* (only when no numeric phrase was found): "new grad", "recent graduate", "entry level", "early career", "university graduate", "campus hiring", "graduate trainee"; the source's seniority label (LinkedIn "Internship" / "Entry level", Himalayas and Jobicy "Entry-level", SmartRecruiters "entry_level" / "internship").
- *Negated* markers never count: "not for freshers", "freshers need not apply", "no freshers", "non-freshers"; and markers about other people: "mentor / mentoring / guide / coach / manage / lead / onboard / train … new grads / entry-level engineers / freshers".

**Several ranges.** Each numeric match is a candidate, tagged:
- *preferred* when its sentence says preferred, nice to have, bonus, plus, ideally or desirable;
- *sub-requirement* when the words just before it say including, of which, out of which or within ("5+ years, including 2+ years with Kubernetes").

The answer is the candidate with the smallest minimum among the plain ones; if there are none, among the sub-requirements; if none, among the preferred. Its maximum comes from the same candidate. This is the student-friendly reading of "the requirement for the role", because postings list the general requirement once and add skill-specific years ("1+ years of experience with React") that are usually the same or higher.

**Result:** `(min, max)` with `max >= min` (a reversed range is dropped), or `(None, None)`.

### Graduation batches

Years 2015–2035, written as `2025`, `'25` or `25` after a full year (`2025-26`, `2025/26`). A list joined by `/`, `,`, `&`, `and`, `or`; a range `2024-2026` or "between 2025 and 2026" is expanded (at most 10 years).

| Phrase | Batches |
|---|---|
| "2025 batch", "2025 passouts", "2025 pass-outs", "2025 graduates" | [2025] |
| "2024/2025/2026 batch", "2025 & 2026 batch" | [2024, 2025, 2026], [2025, 2026] |
| "2025-26 batch" | [2025, 2026] |
| "batch of 2026", "class of 2026", "graduating in 2026", "graduation year: 2025", "year of passing 2025", "YOP 2025", "passing out in 2026" | [2026], … |
| "B.Tech 2025", "BE/B.Tech 2025 & 2026", "MCA 2024 batch" | [2025], [2025, 2026], [2024] |
| "expected graduation between December 2025 and June 2026" | [2025, 2026] |

Never a batch: "founded in 2015", "since 2019", "Summer 2026 Internship", "© 2025", "FY2025", "Python 3.12", a year with no batch, graduation, passing or degree word next to it.

### Backfill from search lexemes

Pool Listings never kept a description (AD-7), so existing rows cannot be re-read in full. But `search_doc` keeps the description's lexemes (weight D) with their positions. The backfill rebuilds an approximate token stream from them: lexemes in position order, English stems mapped back to the words the patterns need (`experi` → experience, `year` → years, `fresher` → freshers, `graduat` → graduating, `entri` → entry, `least` → at least, `passout` → passouts), and a position gap between two numbers read as "to" ("0 to 2" loses its stop word). `extract_from_lexemes(title, lexeme_text)` runs the same rules. It is less precise than the ingest path (no punctuation, so no sentence boundaries and no `+`), and is used only once, for rows that existed before this change. Each Listing re-collected later is extracted again from its full description.

## API changes

- `ListingDraft.seniority` (optional, at most 100 characters): the source's own level label, used only as a fallback signal, never stored.
- `ListingOut` (feed, browse, search, detail): `experience_min_years`, `experience_max_years` (int or null) and `eligible_batches` (list of int, empty when none).
- `GET /api/v1/feed`: three optional params that override the Student's Preferences for this request:
  - `experience`: `any`, `0`, `1`, `2` or `3`;
  - `hide_unstated_experience`: bool;
  - `batch_filter`: bool (uses the Preferences `batch_year`; a no-op without one).
  Omitted, each takes the Preferences value. The response gets `level_filter` with the effective values (`experience_max_years`, `hide_unstated_experience`, `batch_filter`, `batch_year`) so the filter bar can show them. Both `ready` and `provisional` apply them (SQL and its Python twin).
- `GET/PUT /api/v1/preferences`: `experience_max_years` (0–3 or null), `hide_unstated_experience`, `batch_filter`. On `PUT` they default to null / false / false when left out, so an older client stays valid.
- Match Score breakdown: `adjustments`, a list of `{name: "experience" | "batch", points (≤ 0), listing_min_years, student_max_years, eligible_batches, batch_year}`. The score is the components' points plus the adjustments' points. `ALGO_VERSION` 2.
- New task `listings.backfill_levels`, enqueued once by migration 0023.

## Match Score

- **Experience:** when the Student chose a bucket N and the Listing's minimum M > N: −5 points per year over, at most −15.
- **Batch:** when the Student set a `batch_year` and the Listing's `eligible_batches` do not contain it: −15.
- At most −30 in all, and never below 0 (the penalty is cut to the base score). Unknown values never penalise.
- A stored breakdown is valid when components plus adjustments sum to the stored score; an algo-1 breakdown has no adjustments and stays valid until its next re-score.

## Web changes

- **Filter bar** (`web/src/lib/feed.ts`): an Experience select (Any / Fresher / Up to 1 yr / Up to 2 yrs / Up to 3 yrs) in `exp=any|0|1|2|3`, "Hide jobs that don't state experience" in `unstated=hide|show`, and "Only my batch (2026)" in `batch=on|off` (shown only with a `batch_year`). A param that is absent sends nothing, so the API applies the Preferences.
- **Badges** from one pure helper (`web/src/lib/levels.ts`): `experienceBadge(min, max)`: "Freshers welcome" (min 0, max null or 0), "0–2 yrs", "1–3 yrs", "2+ yrs", null when unknown; `batchBadge(batches)`: "2025 batch", "2025–26 batch" (consecutive years), "2024, 2026 batch"; and the "Experience not stated" tag. On feed cards, the listing detail and the dashboard top matches.
- **Preferences** (onboarding step and Settings > Preferences): an experience select, the hide-unstated checkbox, the graduation year (the existing batch year field, relabelled "Graduation year") and "Only show jobs open to my batch".
- **Breakdown** ("Why this score"): one line per adjustment, e.g. "Asks for 3+ yrs; you chose up to 1 yr (−10)", "Open to the 2025 batch; you graduate in 2026 (−15)".

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected |
|---|---|---|
| Fresher bucket | Listings "0-2 years", "1-3 years", unstated | "0-2" and unstated shown, "1-3" hidden |
| Hide unstated | Toggle on, bucket Any | Only Listings with a minimum |
| Batch filter | Student 2026; Listings [2025], [2025, 2026], none | [2025] hidden; the other two shown |
| Batch filter, no year | `batch_filter` on, `batch_year` null | No-op |
| URL override | Preferences bucket 0, `?exp=any` | No experience filter for that request |
| Re-collect | A Listing seen again with a description | Fields recomputed from the new text |
| Re-collect, thin | Seen again with no description | The stored pair kept unless the title alone gives one |
| Unauthorised re-collect | A non-contributing Student re-collects a pool row | Fields untouched (like every other content field) |
| Score | Bucket 1, Listing min 3 | −10 with an `experience` adjustment |
| Score | No bucket, no batch year | No adjustment |

## Code Map

- `api/app/modules/listings/levels.py` -- NEW: the extractor (`Levels`, `extract`, `extract_from_lexemes`, `seniority_is_entry`).
- `api/app/ports/source_adapter.py` -- `ListingDraft.seniority`.
- `api/app/adapters/apify/linkedin_source.py`, `api/app/adapters/job_boards/{ats,aggregators}.py` -- pass the source's level label.
- `api/app/modules/listings/{models,repo,service,schemas,tasks}.py` -- columns, the upsert, `ListingOut` fields, scoring inputs and the backfill task.
- `api/app/modules/profile/{models,schemas,service}.py` -- the three Preferences fields.
- `api/app/modules/matching/{scoring,weights,schemas,service,repo,router}.py` -- the penalty and its breakdown, the feed filters and `level_filter`.
- `api/migrations/versions/0023_experience_batch.py` -- columns, checks and the one-off backfill job.
- `web/src/lib/{levels,feed,preferences,breakdown}.ts` and their tests; `web/src/components/{feed,listings,dashboard,preferences,matching}/…`.
- `README.md` -- a short note.

## Tasks & Acceptance

- [ ] Extractor with a table-driven test matrix of real phrasings (Indian and US postings, tricky false positives).
- [ ] Migration 0023 and the backfill job, with tests.
- [ ] Ingest wiring for every source, with tests.
- [ ] Feed filters, API params, Preferences fields, OpenAPI.
- [ ] Match Score adjustments with tests.
- [ ] Web: filter bar, badges, onboarding, settings, breakdown; helper tests.
- [ ] README note; prod coverage measured read-only.

**Acceptance Criteria:**
- Given a Listing "1-3 years of experience" and a Student on the Fresher bucket, when the feed loads, then it is hidden; with `?exp=any` it shows.
- Given a Listing with no experience stated, then it shows with "Experience not stated", and hides only with the toggle.
- Given a Student graduating in 2026 with the batch filter on, then a "2025 batch only" Listing is hidden and a Listing with no batch info is shown.
- Given a Student on "Up to 1 yr" and a Listing asking for 3+ years, then its Match Score is 10 lower than without the bucket and the breakdown says why.
- Given a Preferences save that changes the bucket, then the Student's scores are recomputed.
- Given migration 0023 on a database with existing Listings, then the backfill job fills the fields in batches inside the drain.

</frozen-after-approval>

## Implementation Notes

- Sentence splitting knows degree and other abbreviations (`B.E.`, `B.Tech.`, `min.`), so "B.E. (2025)" stays one sentence.
- In a title, years count without an experience word ("Java Developer (2-5 Yrs)"); "yoe" is always tied to experience.
- The backfill reads `search_doc` lexemes with `jsonb_agg` of `[pos, lexeme]` pairs of weight D, 200 rows a batch, one commit per batch, and updates a row only if `last_seen_at` has not moved since it was read. It records `listings.levels_backfilled` in `ops_events`.
- The feed filter is applied in SQL (`matching/repo._filtered`) and in the Python twin (`matching/service._level_matches`) used by the provisional feed; both read the same `LevelFilter`.
- Web: `LevelBadges` (in `listing-card.tsx`) renders the badges for cards, the detail page and dashboard top matches; the Preferences editor (onboarding step and Settings) gained the experience select and the two checkboxes; "Batch year" is now "Graduation year".

## Spec Change Log

- "0 years" reads (0, None) ("freshers"), not (0, 0): a posting that says 0 years states a minimum, not a ceiling.
- After the prod spot-check (see Verification), four rules were added:
  - an "overall" / "total" / "cumulative" requirement next to the years ranks above plain ones ("6 to 10 years overall experience … minimum 2 years in agentic AI" is (6, 10), not (2, None));
  - in the lexeme stream, two adjacent rising small numbers read as a range ("3–4 years" loses its en dash entirely, leaving "3 4 years");
  - Postgres month stems (`decemb`, `novemb`, `octob`, `septemb`, `juli`, `januari`, `februari`) are spelled out, so "graduating December 2027" reads;
  - a month right after a year reads "to" ("December 2027 – June 2029" → 2027, 2028, 2029); a range keeps the years in between, so a Student is never hidden by a dropped dash.
- PR #39 review round (supersedes the rules above where they differ):
  - **Linear time.** Whitespace (NBSP and tabs included) is normalised before matching; optional tokens own their leading space; year and degree lists are bounded (12 and 6 items); look-backs are fixed 200-character slices; at most 50 phrases a sentence and 100k characters a text are read. "batch" + 1000 spaces used to take minutes.
  - **Strong zero markers** lower only a stated minimum of at most 1, keeping its maximum ("Freshers can apply. 1-3 years" → (0, 3)); a larger stated minimum wins ("freshers too, but 5 years" → 5; an intern title with "2+ years" → 2). A title marker counts only when it is the role itself ("Internship Program Manager", "Intern Recruiter" do not).
  - **Experience phrases:** glued units ("3yrs", "2-3Years", "6months", "(3-5yrs)"), "N years M months" and "2y6m" as one phrase, "6 months - 2 years" → (0, 2), "6+ months" → 0, "6 plus years" → 6; a months-only phrase never undercuts a years one; the overall look-back stays inside its clause ("5+ years in total, 2 years in Python" → 5); a degree's length ("B.Tech (4 years)") and a technology version ("Java 8 years") are not experience.
  - **Batches:** open-ended phrases ("onwards", "or later", "and above", "or earlier", "by/before/after", a lone "from") and ranges wider than 10 years give none; past-tense "graduated" is not a batch word ("Our CTO graduated in 2016"); the degree look-ahead takes 1-2 digits ("MBA 2024 - 5 years" is no batch). A CHECK keeps `eligible_batches` sorted and distinct.
  - **Backfill** (replaces the migration's outbox row): `listings.levels_source` ('ingest' | 'lexeme' | NULL); ingest from full text sets 'ingest'; the backfill reads and marks only NULL rows. An hourly `listings.levels_sweep` schedule (first due two hours after the migration, so the old release never sees it due; it would pause an unknown kind) enqueues the chain while unmarked rows exist and none is active. A chain that fails after its retries records `listings.levels_backfill_failed`; the next sweep resumes. Lexeme mode reads numbers only (the largest stated minimum; "includ" and other stems mapped back), no description markers, no batches. Every marked row publishes `ListingsIngested` (pool: System; private: per owner), so every Student is re-scored once.
  - **Match Score:** the batch penalty applies only with `batch_filter` on; off, a mismatch is a 0-point `info` line. No zero-point penalty lines.
  - **Preferences:** a PUT that omits the new fields keeps them; changing only `hide_unstated_experience` does not re-score (`batch_filter` does, since it now changes the score).
  - **Web:** "Show all levels" (`exp=any&unstated=show&batch=off`); a failed load shows the level filter last applied; e2e restore lists and a URL round-trip test.
  - **Skipped (recorded, not done):** Hindi / Devanagari digits; two-digit apostrophe pairs ("'25 and '26" without a full year first); "Exp: 3-5" with no unit.

## Verification

**Checks:** API `uv run pytest` (full suite), `uv run lint-imports`, `scripts/check_exposed_schema.py`; web `gen:api`, `lint`, `tsc --noEmit`, `e2e:typecheck`, `npm test`, `build`. Results are in the final report.

**Prod coverage** (read-only session, `default_transaction_read_only = on`; the lexeme path the backfill will use; 1,041 active pool Listings, 26 of them with no description lexemes):

| Measure | Value |
|---|---|
| Experience extracted | 821 (78.9%) |
| Batch info | 36 (3.5%) |
| Minimum 0 (fresher) | 485 |
| Minimum 1 / 2 / 3 | 43 / 72 / 78 |
| Minimum 4+ | 143 |
| Not stated | 220 |
| Visible in bucket Fresher / ≤1 / ≤2 / ≤3 (stated only) | 485 / 528 / 600 / 678 |

By source (active, experience, batch): LinkedIn 626 / 568 / 34, Greenhouse 164 / 124 / 1, Ashby 97 / 46 / 0, SmartRecruiters 66 / 27 / 0, Lever 59 / 38 / 0, Himalayas 24 / 15 / 0, Jobicy 5 / 3 / 1. Batch years found: 2024 (1), 2025 (2), 2026 (7), 2027 (25), 2028 (19), 2029 (5).

**Prod coverage after the review round** (same read-only method, same 1,041 Listings; the backfill now reads numbers only and no batches in lexeme mode):

| Measure | Value |
|---|---|
| Experience extracted | 812 (78.0%) |
| Batch info | 0 (by design: batches come only from full text at ingest) |
| Minimum 0 (fresher) | 460 |
| Minimum 1 / 2 / 3 | 38 / 62 / 78 |
| Minimum 4+ | 174 |
| Not stated | 229 |
| Visible in bucket Fresher / ≤1 / ≤2 / ≤3 (stated only) | 460 / 498 / 560 / 638 |

By source (active, experience): LinkedIn 626 / 562, Greenhouse 164 / 125, Ashby 97 / 45, SmartRecruiters 66 / 27, Lever 59 / 36, Himalayas 24 / 15, Jobicy 5 / 2. Fresher fell from 485 to 460: description "fresher" markers are no longer read from lexemes (negation is lost) and strong markers no longer override larger minimums. Two more samples of 15 were checked by hand; one fix ("6 plus years" was missed); accepted: "2-5 yrs … 3 years relevant" reads 3 in lexeme mode (the largest minimum, by design), and description-only intern cues ("student graduating …") give no value in lexeme mode.

**Spot-check** (three random samples of 15, ten with a value and five without, read by hand against the lexeme context):
- Fixed: "3–4 years" read as 4 (en dash lost); "6 to 10 years overall … minimum 2 years" read as 2; "graduating December 2027" and "December 2027 – June 2029" not read as batches.
- Accepted misses: "5 years in web operations" with no experience word nearby (not stated, so shown by default); "must be graduating, obtain degree June 2028" (words between the cue and the year); "Senior … 8 years … at least 4–5 years applied AI" reads (4, 5), not 8 (outside every bucket either way).
- Correct: interns and apprentices (0), "3 to 7 years", "4-7 years backend experience", "minimum 5 years", company history ("founded 2013", "since 2022") and "graduating status within CNCF" ignored.

**Risks:**
- The lexeme backfill is less precise than ingest (no punctuation, no "+", stop words gone); each Listing is re-extracted from its full description on its next collection.
- Greenhouse fetches details for at most 15 postings a board, so some drafts arrive without a description and stay "not stated" until a later run.
- Many intern postings carry `job_type` full_time; the intern title still gives 0.
- The sweep's first run is two hours after the migration; a deploy that leaves the old release running longer than that would see its scheduler pause the unknown `listings.levels_sweep` row (unpause it by hand: `UPDATE app.schedules SET paused = false WHERE kind = 'listings.levels_sweep'`).
- Until the backfill and re-collections finish, pre-existing Listings show no batches (lexeme mode reads none).
