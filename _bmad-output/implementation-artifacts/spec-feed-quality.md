---
title: 'Feed quality (v1.0.11)'
type: 'feature'
created: '2026-12-15'
status: 'in-progress'
baseline_commit: '3624189'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/test-reports/e2e-browser-2026-12-15.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-experience-and-batch-filter.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-multi-source-collection.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-3-1-deterministic-match-score-with-a-breakdown.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The 2026-12-15 live audit (BUG-A to BUG-E, UX-1, UX-5) found that the owner, an Indian fresher who uses the app daily, sees no fresher job at all in the feed:
- **Locations.** "Bengaluru" finds 3 of the owner's 166 scored Listings and "Bangalore" finds 80. The same split exists for Gurgaon/Gurugram, Bombay/Mumbai, and in the Preferences locations that pick the candidate set.
- **Score.** The Match Score puts a 2-skill Listing whose 2 skills the Student both has at 90 (Paytm "Forward Deployed Engineer"). Meanwhile every fresher Listing scores 35–61 against a threshold of 70.
- **Job type.** Intern postings arrive with no job type or as full-time, so the Internship chip misses them. Only 8 of 166 are typed.
- **Duplicates.** Bosch and Onit post the same requisition several times: 6 groups, 7 extra cards. Two of the four dashboard top matches are the same job.
- **Skills page.** /settings/skills is 665 px wide on a 412 px phone, and it shows `(cid:136)` glyph codes and entries cut mid-sentence.
- **Empty state.** An empty, filtered feed does not say which filter emptied it.

**Approach:** Six small, independent fixes, each measured on a read-only prod snapshot:
1. City aliases everywhere locations are compared, from the shared place list.
2. A fairer Match Score (algo 3): shrink the skill ratio of short skill lists, and add a level-fit bonus for students.
3. Internship inferred from the title, at ingest and by a batched backfill.
4. Duplicate postings collapsed to one card at read time.
5. Resume text cleaned at extraction and on display, and the Skills page wraps.
6. An empty feed names the filters that emptied it, with one-click ways out.

## Boundaries & Constraints

**Always:**
- **One place list.** Aliases come from `listings/places.py` (`INDIA_CITIES`); there is no second list.
- **Conservative merging.** Cards merge only on the existing cross-source fingerprint (`company|title|city bucket`). Different cities stay separate, and a pinned (tracked) copy is never hidden.
- **Explainable scores.** Every change to the Match Score shows in "Why this score". `ALGO_VERSION` is bumped, and every Student is re-scored once after deploy, triggered by new code (a schedule row due after the old release is gone). The migration outbox is never used.
- **Backfills fit Render's free tier:** batched (200 rows), resumable through a marker column, re-enqueued with a cursor inside the 240 s drain, and started by an hourly sweep (the levels-backfill pattern).
- **Deterministic and pure:** the alias expansion, internship inference, collapse key, text cleaning and scorer have no I/O.

**Ask First:** none. The user listed the items and their rules up front. Decisions taken where the brief left room are listed below.

**Never:**
- No prod writes outside a deploy's migration and jobs. No Apify runs.
- No synonym folding of titles ("SDE I" is not "Software Development Engineer 1").
- No hard exclusion by score: the level fit only ranks.

## Decisions

1. **Aliases by expansion, not a SQL function.**
   - A location term is matched as before: a case-insensitive substring, so a partial "Beng" still works.
   - In addition, each Indian city named in the term (word-bounded) adds every spelling of its canonical city, matched as whole words (`~* '\m(bengaluru|bangalore)\M'` in SQL, `\b…\b` in the Python twin).
   - This covers the feed's `location` filter, the provisional feed's Python twin, and the Preferences locations of the candidate query.
   - Browse search turns a city token into an OR group of its spellings in the tsquery (`(bengaluru:* | bangalore:*)`), so either spelling finds the same Listings.
   - **Satellites** (Thane, Navi Mumbai, Mohali, GIFT City) share their metro's fingerprint bucket. A search for the metro includes them, but a search for a satellite matches only itself, so "Thane" does not return all of Mumbai.
   - **Puducherry / Pondicherry** move from the state list to the city map.
2. **Skill evidence (algo 3).** The skill ratio is shrunk toward 50 % by 4 pseudo-skills and never raised: `ratio' = min(m/n, (m + 2) / (n + 4))`.
   - 2/2 → 67 % (47 of 70 points); 1/1 → 60 %; 8/10 → 71 %; 15/24 → 61 %. A ratio at or below 50 % is unchanged.
   - The skills component reports `undamped_points` when the shrink cost points. "Why this score" says: "This job lists only 2 skills, so a full match counts for less: 47 of 70 instead of 70."
3. **Level fit (algo 3).** This is a `level_fit` adjustment of **+10** (capped at 100) for a Listing that fits the Student's level:
   - **Fits:** the stated minimum experience is at or below the Student's bucket, or the Listing is an internship.
   - **The bucket:**
     - the Preferences experience (Fresher = 0 … Up to 3);
     - when that is **Any**, the bucket is inferred as Fresher if the graduation year is this year or later, or last year ("still a student or a new graduate").
   - The inferred bucket gives the bonus only; the experience penalty stays tied to an explicit bucket.
   - Unstated experience is neutral (no bonus, no penalty).
   - Reason: the owner's experience is Any with graduation year 2027. Without the inference, the level fit would never apply to the user it is for (audit gap 3).
4. **Re-score after deploy.**
   - A new hourly `matching.rescore_sweep` schedule (migration 0024, first due two hours after the migration) marks stale every owner with a stored score whose `algo_version` is older than the code's.
   - It is a no-op once everyone is on algo 3, and it covers any future bump.
5. **Internship inference** (`listings/jobtype.py`, pure):
   - **Strong** title terms (intern, interns, internship(s), "summer analyst/associate/intern", "industrial training") set `internship` when the source gave none or said `full_time`.
   - **Weak** terms (trainee, apprentice, apprenticeship) fill only a missing type. In India these are often full-time programmes, and the source's own label wins.
   - Word-bounded, so "internal" and "international" never match.
   - A title where the term names who the role serves is skipped ("Head of Interns", "Intern Recruiter", "Internship Program Manager"). This reuses the levels extractor's role-marker rule.
   - Other types (`part_time`, `contract`) are never changed.
6. **Backfill marker.**
   - `listings.quality_version` (smallint, NULL = never refined by this release's rules). Ingest writes 1.
   - The `listings.backfill_quality` chain, started by the hourly `listings.quality_sweep`:
     - infers the job type;
     - fills a missing fingerprint (530 of 626 active LinkedIn rows predate fingerprints);
     - marks each row 1.
   - It publishes `ListingsIngested` only for rows whose job type changed, because a job-type filter in Preferences may change the candidate set.
7. **Collapse at read time, not by deleting or superseding.** Duplicates are separate requisitions of the same source, each alive on its board. Superseding would fight the next board pass, and the expiry/pin rules would have to learn about it. A read-time `NOT EXISTS` over the existing fingerprint index is safe to roll back and leaves the data untouched.
   - **Feed** (stored and provisional), **dashboard top matches** (the feed) and **hidden-below counts:** a copy is hidden when a better sibling with the same fingerprint is visible to the Student, unexpired, passes the same filters and threshold, and has a stored score.
     - "Better" = (pinned, source precedence, score, newest `first_seen_at`, id).
     - A pinned copy is never hidden.
   - **Browse and search:** the same rule without the score. In search, the better sibling must also match the query.
8. **Resume text.**
   - `interpret` cleans the text before it splits sections:
     - `(cid:N)` at a line start becomes a bullet, elsewhere it is dropped;
     - zero-width characters and soft hyphens are dropped, and odd whitespace is collapsed;
     - a comma glued between two letters gets a space.
   - `_entries` re-joins a wrapped line to the one before when it starts in lower case or the line before ends with a joiner (`,`, `&`, `/`, `-`, `(`, "and", "of", "to", "in", "for", "with"…).
   - Stored entries are cleaned and re-joined on read (`SkillProfileOut`). The web also strips `(cid:N)` and wraps with `overflow-wrap:anywhere` and `min-w-0`.
   - No re-extract endpoint (optional in the brief; not cheap here).
9. **Empty state.** It is built from the bar's own labels:
   - The message names the active filters: "No jobs match Fresher + Hide jobs that don't state experience + Only my batch (2027) at your threshold of 70."
   - Buttons, shown only when they apply: **Show all levels**, **Clear filters**, **Show below my threshold**, **Lower your threshold (70)** (focuses the slider).

## Data model

Migration `0024_feed_quality`:

| Change | Rule |
|---|---|
| `listings.quality_version smallint` | NULL = never refined; CHECK `quality_version > 0`; partial index `(id) WHERE quality_version IS NULL` |
| `schedules` row `listings.quality_sweep` | hourly, first due `date_trunc('hour', now()) + 2 h`, id `…0025` |
| `schedules` row `matching.rescore_sweep` | hourly, first due `date_trunc('hour', now()) + 2 h`, id `…0026` |

The migration enqueues nothing. Adding a nullable column with no default is metadata-only.

## API changes

- `ScoreComponent.undamped_points` (int or null): the skills points before the short-list shrink. Set only when the shrink cost points.
- `ScoreAdjustment.name` gains `level_fit`, and `points` may be positive (only for `level_fit`). New field `inferred` (bool): the bucket was inferred from the graduation year.
- `ALGO_VERSION` 3. A stored algo-2 breakdown stays valid (its points still sum to its score) until the sweep re-scores it.
- `SkillProfileOut.education` / `.experience`: cleaned and re-joined on read.
- No new endpoint or parameter. The `location` and `q` parameters keep their contracts, and only what matches widens.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected |
|---|---|---|
| Alias | `location=Bengaluru`; Listings "Bangalore", "bengaluru, India", "Pune" | first two shown |
| Partial | `location=Beng` | substring as before ("Bengaluru" only; no expansion) |
| Satellite | `location=Thane` | Thane only; `location=Mumbai` includes Thane |
| NCR | `location=Delhi` | Delhi, New Delhi, NCR, Delhi NCR; not Gurugram or Noida |
| Prefs | Preferences location "Bangalore" | candidate set includes "Bengaluru" Listings |
| Search | `q=backend bangalore` | a Listing whose text says "Bengaluru" matches |
| Short list | 2/2 skills | skills 47/70, `undamped_points` 70 |
| Long list | 3/10 skills | unchanged (30 %) |
| Fit | Any + graduation 2027, Listing min 0 | +10 `level_fit`, `inferred` true |
| No fit, inferred | Any + 2027, Listing min 3 | no adjustment |
| Explicit | Up to 1 yr, Listing min 1 | +10; min 3 → −10 (unchanged) |
| Intern type | Fresher, Listing unstated, `internship` | +10 |
| Unstated | Fresher, unstated full-time | 0 |
| Intern title | "Software Engineer Intern", type NULL / `full_time` | `internship` |
| Weak | "Apprentice - Engineer", `full_time` | unchanged; NULL → `internship` |
| Staff | "Intern Recruiter", "Head of Interns", "Internal Tools Engineer", "International Sales" | unchanged |
| Duplicates | 3 Bosch copies, same title and city | one card (best by the order above) |
| Pinned | 2 copies, the worse one pinned | both shown |
| Cities | same title, Pune and Bengaluru | two cards |
| Resume | "(cid:136) Built APIs" / "using Django" | "• Built APIs using Django", one entry |

## Code Map

- `api/app/modules/listings/places.py` -- `SATELLITES`, `city_aliases`, `alias_regex` / `alias_sql_regex`; Puducherry in the city map.
- `api/app/modules/listings/jobtype.py` -- NEW: `infer_job_type(title, job_type)`.
- `api/app/modules/listings/levels.py` -- `title_names_role(title, pattern)` shared with jobtype.
- `api/app/modules/listings/{service,repo,models,tasks}.py`:
  - inference at ingest, alias expansion in the candidate query and in search, and the collapse in browse and search;
  - `ScoringInput.job_type`;
  - `quality_version`, the backfill and its sweep.
- `api/app/modules/matching/{scoring,weights,schemas,service,repo,tasks}.py` -- algo 3 (shrink and level fit), the profile's inferred bucket, the feed collapse (SQL and Python twin), aliases in the feed filter, `rescore_sweep`.
- `api/app/modules/profile/{extraction,router}.py` -- text cleaning and re-joining; cleaned entries on read.
- `api/migrations/versions/0024_feed_quality.py` -- the column, index and two schedule rows.
- `web/src/lib/{breakdown,feed,skill-profile}.ts` and their tests -- breakdown lines, empty-state summary, `cleanResumeText`.
- `web/src/components/{matching/score-breakdown-view,feed/feed-view,skills/skill-profile-editor}.tsx`, and other settings pages -- display.
- `web/e2e/` -- the empty-state and Skills-page-width tests.

## Tasks & Acceptance

- [x] Aliases (places, feed filter and twin, candidate query, search) with tests.
- [x] Algo 3 (shrink, level fit, inferred bucket, breakdown fields, web lines) with tests.
- [x] Internship inference at ingest, migration 0024, the quality backfill and sweep, with tests.
- [x] Read-time collapse (feed, provisional, counts, browse, search) with tests.
- [x] Rescore sweep with tests.
- [x] Resume cleaning (extraction, read path, web) and Skills-page wrapping, with tests.
- [x] Empty-state summary, with helper tests and e2e.
- [ ] Prod before/after measured read-only; all checks green. (Measured; the full DB pytest run is pending, blocked by Docker.)

**Acceptance Criteria:**
- Given Listings in "Bangalore" and "Bengaluru", when the feed filters by either spelling, then both give the same result. The same holds for Preferences locations and browse search.
- Given a 2-skill Listing whose 2 skills the Student has, then its skills component is below that of an 8-of-10 Listing, and "Why this score" says why.
- Given a Student on Fresher (or Any with graduation year 2027) and a fresher or intern Listing, then it gets +10 with a `level_fit` line. An unstated Listing gets nothing.
- Given "Software Engineer Intern" with no type or full-time, then after ingest or the backfill it is `internship` and the Internship chip shows it.
- Given three copies of a Bosch requisition (same title and city), then the feed, dashboard and browse show one card. With different cities they show one card per city, and a pinned copy always shows.
- Given resume text with `(cid:136)` and wrapped lines, then the stored and displayed entries are clean, and /settings/skills is not wider than a 412 px phone.
- Given a filtered feed with no result, then the empty state names the filters and the threshold, and offers the matching buttons.
- Given a deploy, then within the sweep's first runs every Student is re-scored with algo 3 and every Listing is refined, inside the drain limits.

</frozen-after-approval>

## Implementation Notes

- **Why the dedupe missed the duplicates (BUG-D).**
  - The ingest fingerprint dedupe only compares a row against copies from *other* Sources (`pool_copies`).
  - Bosch (SmartRecruiters) and Onit (Lever) post one requisition several times under different `source_job_id`s. Those rows have equal fingerprints, but they come from the *same* Source, so nothing merged them.
  - LinkedIn rows had no fingerprint at all: on prod, 530 of 626 active rows had `fingerprint IS NULL`. The quality backfill fills these (`COALESCE`, never overwriting).
- **Why the collapse happens at read time.** It hides nothing for good, and keeps every copy's Applications, pins and scores. A merge at write time would have to re-point pins, Applications and scores between rows, and could not be undone.
  - The shadow rule is a correlated `NOT EXISTS` that ranks siblings by (pinned, precedence, score, first seen, id).
  - It uses the same filters as the outer query, so a copy that a filter hides never shadows one that is shown. A shadowing copy must also be shown (it clears the threshold) for its sibling to disappear.
  - The provisional feed and the "hidden below the threshold" count use the Python twin `collapse_duplicates`.
  - The dashboard's Top matches reads `GET /feed`, so it gets the collapse for free.
- **City aliases** come from `places.city_aliases`. Satellites (Thane, Navi Mumbai, Mohali, GIFT City) keep only their own name, so "thane" does not widen to Mumbai.
  - SQL uses a word-bounded `~*` next to the old `ILIKE` substring; the Python twin mirrors it.
  - Search ORs a city token's spellings in the tsquery, because the english stemmer gives `bangalor` vs `bengaluru`.
- **Algo 3.**
  - Shrinkage: skills ratio = `min(m/n, (m+2)/(n+4))`. When this damps a score, the breakdown keeps `undamped_points`, and "Why this score" says so.
  - Level fit: `+10`, capped at 100, when the Listing's stated minimum fits the bucket, or when it states none and is an internship.
  - An Any bucket with a graduation year of this year or last counts as Fresher for the bonus only. Inferred buckets never penalise.
  - `rescore_sweep` (hourly, from new code) marks every owner with an older `algo_version` stale.
- **Internship inference** (`listings/jobtype.py`). Strong terms (intern, internship, summer analyst/associate/intern, industrial training) override `full_time` and `None`. Weak terms (trainee, apprentice) only fill `None`. Other stated types (part-time, contract) are kept.
- **Resume cleaning** happens at the source (`clean_text`, `_entries` rejoin) and again on read (`tidy_entries` in the skill-profile router), so existing profiles display clean without re-extraction. The web adds `cleanResumeText` plus `overflow-wrap:anywhere` / `min-w-0` (also on the app shell's `<main>`).

## Spec Change Log

- The empty state also offers **Show below my threshold** and **Clear filters** when they apply. **Lower your threshold (N)** focuses the slider and does not save a value.
- The location placeholder was left unchanged: the bar fits at 412 px.
- **Review patch round (PR #40).**
  - **Duplicate collapse** (`listings/dedupe.py`).
    - Copies rank by: pinned by this viewer, then score, precedence, newest, id. So with Show below on, a copy at or above the threshold always beats one below it.
    - "Pinned" means the viewer's own application row, read through the bare `applications` table so import-linter holds. A viewer-saved copy is never hidden and never hides another copy.
    - Same-source copies collapse only when the full normalised location string is equal, and never on the `in`, `remote` or empty buckets. Cross-source copies keep the fingerprint bucket rule.
  - **Internship inference.**
    - Never applied to `manual` Listings.
    - Negation is read on the raw title (non-, ex-, post-, pre-intern).
    - Skipped for "intern conversion/platform/to full time", and for any title with a staff word anywhere (manager, recruiter, hiring, mentor and so on).
    - Weak terms (trainee, apprentice, GET, MT) no longer infer.
    - The backfill writes one `UPDATE … FROM unnest(…)` per batch and recomputes fingerprints whose bucket changed.
  - **Scoring.**
    - The short-list shrink applies only below 6 listed skills.
    - `undamped_points` is set only when the shrink lowered the ratio.
    - The internship level-fit needs a bucket of 1 year or less and a positive base.
    - The inferred Fresher year uses Asia/Kolkata. The rescore sweep also marks owners whose stored inferred bonus lapsed (new year), and it waits while the quality backfill is pending.
  - **Schedules.** The first run is now()+2h. The scheduler un-pauses known global kinds paused as `schedule.invalid`. The algo probe is an `EXISTS`.
  - **Aliases.**
    - Search expands city spellings over title, company (weights A/B) and location only, never the description. The trigram fallback tries every spelling.
    - `ncr` is not expanded. "greater noida" is a satellite.
    - Accents are folded (NFKD) and `_` counts as a word boundary.
  - **Resume cleaning.**
    - `+`, `a`, `an` and `as` no longer join lines.
    - No join before a camel-case brand (iOS, eBay, npm) or a heading-like line.
    - "word-" joins the next lowercase line without a space.
    - `(cid:N)` inside a word maps to a ligature, or is dropped.
  - **Empty state.**
    - Lower threshold needs a hidden-below count.
    - Clear filters follows `isFiltered`.
    - No hidden notice on an empty feed.
    - The button centres and briefly highlights the slider.
- **Accepted, not changed.**
  - During a rolling deploy, old instances may briefly read breakdowns written by algo 3, and the reverse. Breakdown validation tolerates the extra fields, and the window closes when the rescore sweep finishes.
  - The e2e Preferences test writes to the prod test account's Preferences, and it restores them afterwards.

## Verification

**Prod, read-only, owner `445ba602…`** (threshold 70; Preferences: Bangalore, Pune, Hyderabad, Mumbai, Gurgaon, Delhi; internship + full-time; Any; 2027 batch). "After" means the new code applied to today's prod rows, before any deploy or backfill.

| Measure | Before (algo 2) | After (algo 3 + aliases + inference + collapse) |
|---|---|---|
| Candidates | 166 | 351 (the Bangalore alias pulls in 189 Bengaluru Listings) |
| Score histogram (by 10) | 0:5 10:15 20:27 30:43 40:40 50:21 60:11 70:3 90:1 | 0:8 10:27 20:43 30:82 40:94 50:67 60:25 70:5 |
| At or above 70 / 50 | 4 / 36 | 5 / 97 |
| Fresher Listings (min 0) | 17: median 53, 0 at or above 70 | 42: median 57, 3 at or above 70 |
| Paytm FDE (2 skills) | 90, rank 1 | 66, rank 14 (skills 46 of 70, undamped 70) |
| Top 4 | Paytm 90, Bosch C++ 79 ×2, OpenAI 74 | Richpanel FS Intern 76, Zoca FDE 76, Bolna Backend 74, GreedyGame FS Intern 70 |
| Internship-typed among candidates | 8 of 166 | 32 of 351 (19 stored + 13 inferred) |
| Pool internship (active, 1,044) | 203 | 444 (241 LinkedIn rows retyped: 179 full-time, 62 untyped; a 40-row sample was all genuine intern roles) |
| Duplicate extra cards among candidates | 7 (6 groups) | 17 found, 0 shown after the collapse (334 cards) |
| Pool duplicate extra rows (shared pool, fingerprints filled) | not measurable (LinkedIn had none) | 43 in 38 groups, all collapsed at read time |
| Location filter: Bengaluru / Bangalore | 3 / 80 | 255 / 255 |
| Gurugram / Gurgaon, Mumbai / Bombay | 0 / 6, 22 / 0 | 19 / 19, 22 / 22 |

**Checks.**
- API: `lint-imports` (9 kept, 0 broken). The new tests pass (`test_feed_quality.py` and `test_feed_quality_db.py`: 114). The pure suites pass (scoring, levels, extraction, fingerprint, skills, source adapter).
- The full DB suite and `check_exposed_schema.py` were not completed: Docker Desktop hung mid-run (see the report).
- Web: `gen:api`, `lint`, `tsc --noEmit`, `e2e:typecheck`, `npm test` (270 pass) and `build` are all green. The e2e suite runs against the deployed site, so the new specs run after deploy.
