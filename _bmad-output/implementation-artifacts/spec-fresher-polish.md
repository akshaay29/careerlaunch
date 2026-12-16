---
title: 'Fresher polish (v1.0.13)'
type: 'feature'
created: '2026-12-16'
status: 'in-progress'
baseline_commit: '522db9b'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-feed-ux.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-feed-quality.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-experience-and-batch-filter.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-Careerlaunch-2026-11-07/ARCHITECTURE-SPINE.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The 2026-12-16 end-to-end audit on the owner's account (an Indian fresher who opens the app daily) found:
- **Fresher feed:** 7 of 26 Fresher jobs were wrong: "Senior AI/LLM Engineer" (Kake), "AI Lead Developer" (Continental), Flexiple FDE (2+ yrs on its page), OpenAI Applied AI Engineer.
- **Filter race:** two chip clicks about 50 ms apart lose one change (5 of 5 tries).
- **Lever descriptions** show ". " instead of bullets.
- **Deadlines:** a saved job cannot get a personal deadline or reminder, so "Upcoming deadlines" is always empty.
- **Duplicates across city spellings:** Bosch "Devops - CI/CD Engineer" shows for "bangalore, India" and "bengaluru, India".
- **Job types:** EarnIn "Marketing Engineer Contractor" is an Internship; 5 of 46 Fresher jobs are untyped; QAD "Apprentice" is untyped.
- **Old postings:** a 2019 Squarepoint posting ranks #14 (67); "Posted 87 months ago"; no "may be closed" on the job page; cards show the age and the date twice.
- **Tracker:** delete lands on /listings; the back link says "All Listings"; board drop targets are only as tall as their cards.
- **Refresh card:** every run is estimated at USD 0.10 but costs USD 0.20; the cooldown line is shown twice.
- **Tour** step "Connect Apify" shows when a key is connected.
- **Skills page:** glued words ("RelevantCoursework: DataStructures") and entries cut mid-word ("Developed a Re").
- **Facets** add about 0.5 s to every first feed page.

**Approach:** Eight changes: seniority in titles, personal deadlines, the filter race, data fixes (bullets, city aliases, contract type, old postings), "Not interested", keyword search in the feed, new-jobs counts on the dashboard, and the small fixes.

## Boundaries & Constraints

**Always:**
- Shared Listings are never altered for one Student: "Not interested" is a per-Student row.
- SQL filters keep their Python twins (`matching.service.matches_filters`), so facet counts equal cards.
- Backfills are batched, resumable and enqueued by an hourly sweep from new code (the existing `listings.quality_sweep` and `matching.rescore_sweep` rows; no migration enqueues anything).
- Prod is read-only for measurements (`default_transaction_read_only`).

**Ask First:** none (the brief is explicit; the decisions where it left room are below).

**Never:**
- No Apify runs. No migration outbox enqueue. No hidden old postings (they are ranked lower and flagged, never removed).

## Decisions

1. **Seniority in titles** (`listings.relevance.senior_marker(title, company)`, pure).
   - Markers: senior, sr, snr, staff, principal, lead, leader, manager, management, head, director, vp, vice president, chief, cto, architect, distinguished, fellow, expert, experienced; a level suffix II, III, IV, V, 2–5, "level 2–9", "grade 2–9", and **L4 and up** (L3 is a new-grad level at large companies, so it is not senior here; ingest's relevance filter is unchanged).
   - The company's own name is removed from the title first ("LeadSquared", "Senior Living Co." never count).
   - Soft words give way as in ingest: "lead"/"leader" to a junior marker ("Team Lead Intern", "Lead Trainee"); manager, architect and the other soft words to "intern" only. Hard words (senior, staff, principal, head, director…) and level suffixes never give way.
   - Stored as `listings.senior_title boolean` (NULL = not computed, read as not senior), written at ingest and by the quality backfill (QUALITY_VERSION 2).
   - **Feed filter:** with an experience bucket of Fresher or up to 1 yr (Preferences or the `exp` override), cards with `senior_title` are hidden: SQL `senior_title IS NOT TRUE` plus the twin in `_level_matches`. Facet experience counts follow (Fresher / up to 1 yr hide them, Any / 2 / 3 do not).
   - **Match Score, algo 4:** a `seniority` penalty of **−15** when the Student's level is at most 1 year (the Preferences bucket, or Fresher inferred from a recent graduation year), so it also ranks senior roles down when the filter is off (Any, or "Show all levels"). Explained: "Senior role ("Lead") for your level: −15 points".
   - **Unstated experience:** **−5** (`unstated_experience`) when the Preferences bucket is at most 1 year, the Listing states no experience and is not an internship (an internship already fits, algo 3). An inferred bucket never penalises (as in algo 3). Explained in "Why this score".
2. **Personal deadline and follow-up date** on every Application: `applications.personal_deadline date` and `applications.follow_up_on date` (0026, nullable).
   - `PATCH /applications/{id}` takes both (null clears; from 2000-01-01; at most 5 years ahead).
   - `GET /applications/deadlines` returns one row per date that falls in the window, with `kind`: `listing` (the Listing's deadline, as today), `personal` ("Your deadline"), `follow_up` ("Follow up"). Same statuses (Saved, Applied, Interview), same window and order (date, then title), at most 20.
   - Edited on the Application page (two date inputs) and in the Tracker list (an inline "Dates" editor per row). The dashboard card shows the kind.
   - **Daily alert email:** there is none to extend (only an `alert_frequency` Preference exists, no sender), so nothing is added; see Risks.
3. **Filter race:** every control sends an updater (`(current) => next`) instead of a finished value. The page applies it to the latest requested controls (a ref holding the last `router.replace` target until the URL catches up, or 3 s), so a second click before the URL updates builds on the first. Pure helpers in `lib/feed.ts` (`applyControlsUpdate`, `latestControls`) with tests; an e2e test clicks two chips back to back.
4. **Data fixes.**
   - (a) **Bullets:** a line starting with ".", "·", "-", "*", "o" or a bullet glyph followed by a space is a bullet in `listings.description` (API, for new text) and in `lib/listing-description.ts` (web, for text already stored).
   - (b) **City aliases in duplicates:** `dedupe.location_key` (and its SQL twin) rewrites pure alternative spellings to the canonical one (bangalore→bengaluru, bombay→mumbai, madras→chennai, calcutta→kolkata, gurgaon→gurugram, cochin→kochi, trivandrum→thiruvananthapuram, mysore→mysuru, mangalore→mangaluru, vizag→visakhapatnam, baroda→vadodara, pondicherry→puducherry, new delhi→delhi). Satellite towns, Secunderabad and NCR are not rewritten, so they never merge with their metro.
   - (c) **Job type:** "contract", "contractor", "contractual" in a title (not "smart contract") makes a Listing `contract`, never `internship` (a new allowed value: CHECK widened in 0026; LinkedIn "Contract" maps to it too; web label "Contract"). Apprentice titles stay untyped (Indian apprenticeships are usually full-time programmes; the Internship chip does not take them). The quality backfill re-reads every Listing (QUALITY_VERSION 2).
   - (d) **Old postings:**
     - Ages from 12 months render in years ("Posted 7 years ago", "Posted 1 year ago").
     - A feed card shows one date line: the age ("Posted 5 days ago", with the full date in a tooltip) plus "Apply by …" when there is a deadline.
     - The job page shows the age and the "may be closed" flag.
     - **Match Score, algo 4:** `old_posting` **−10** when the posting date (else first seen) is more than **90 days** before today (IST). Never hidden. The hourly `matching.rescore_sweep` also re-scores Students with a stored score of a Listing that has crossed 90 days without the penalty (score above 0), so stored scores age.
5. **"Not interested":** `app.listing_dismissals (owner_id, listing_id, created_at)`, PK both ids, CASCADE from accounts and listings, forced RLS (0026). Owned by matching.
   - `PUT /feed/hidden/{listing_id}` (a Listing I can see; idempotent; 204), `DELETE /feed/hidden/{listing_id}` (204), `GET /feed/hidden` (newest first, at most 200: id, title, company, hidden_at).
   - Excluded from the feed page, the duplicate collapse (a hidden copy never hides another), facets, the below-threshold count, the provisional feed, the new-jobs count, and so the dashboard's top matches. The job page and search still open it.
   - Web: "Not interested" on feed cards and the job page; an Undo toast (the toast gains an optional action); Settings → "Hidden jobs" lists them with Unhide.
6. **Keyword search in the feed:** `q` (2–100 characters) on `GET /feed`: every token must prefix-match the title, company or skills (`search_doc` weights A, B, C; the description is not searched), built by the browse search's `search_tokens` (no user tsquery syntax). Only stop words is a 422. The Python twin gets the matching ids from one query over the scored set. URL param `q`; a search box in the bar (on phone it sits in the compact bar beside "Filters (N)"); debounced 400 ms like the location.
7. **New-jobs count:** `GET /feed/new-count?since=` returns `{count, since, scoring}`:
   - without `since`: the baseline the next feed visit will use (the last visit when more than 30 minutes ago, else the current session's baseline) → dashboard "N new jobs since your last visit" linking to `/feed?new=1`;
   - with `since` (a refresh run's start): "N new jobs from this refresh" when a refresh finishes; `scoring` is true while the Student's scores are stale (the card re-reads every 5 s for up to a minute).
   - The count is the cards the feed shows at the threshold with the Preferences' level filters, new by `GREATEST(first_seen_at, first_scored_at)`, minus hidden jobs.
8. **Small fixes.**
   - Tracker delete returns to /tracker; the Application page's back link is "Back to Tracker".
   - Board columns stretch to the board's full height as drop targets.
   - **Refresh cost:** `APIFY_PRICE_PER_ITEM_USD` 0.001 → **0.002** (config default and `render.yaml`), so a 100-item run is estimated at USD 0.20, the measured cost (see Verification). The per-run cap default (0.25) still admits it.
   - The Refresh card's button no longer repeats the cooldown line (the card's "Next" row says it).
   - Tour: the last step reads "Your Apify connection" ("Apify is connected. Open Settings to change spend caps…") when a key is connected, else "Connect Apify in Settings".
   - **Facets after cards:** the first page is fetched without facets; the counts come from a second request (`include_facets`, `limit=1`) started once the cards are shown, cached per query as today.
   - **Resume text:** the web splits a glued word at a lower→Upper boundary when the word has 9+ letters and the next part is a capitalised word (not an acronym), except known brands (JavaScript, TypeScript, GitHub, LinkedIn, TensorFlow, WordPress, PowerPoint, HackerRank, LeetCode…; PostgreSQL, FastAPI, NumPy, iOS, macOS are acronym or short cases and never split). The API cuts a new entry at a word boundary with "…"; the web trims a stored entry that was cut mid-word (300 characters, no end punctuation) the same way.

## Data model

Migration `0026_fresher_polish` (`lock_timeout` 5 s):

| Change | Rule |
|---|---|
| `listings.senior_title boolean` | NULL = not computed (read as not senior) |
| `listings_job_type_check` | adds `'contract'` (dropped and re-added `NOT VALID`, then validated) |
| `listings_quality_pending_idx` | rebuilt as `WHERE quality_version IS NULL OR quality_version < 2` |
| `applications.personal_deadline date`, `applications.follow_up_on date` | nullable, no default |
| `app.listing_dismissals` | new owner table, forced RLS, CASCADE from accounts and listings, index on `listing_id` |

Nothing is scheduled or enqueued: the existing hourly `listings.quality_sweep` (new code) finds the version-1 rows, and `matching.rescore_sweep` re-scores everyone for algo 4 once the backfill is done.

## API changes

- `GET /feed`: `q`; `facets.experience` counts follow the seniority rule.
- `GET /feed/new-count`, `PUT/DELETE /feed/hidden/{listing_id}`, `GET /feed/hidden`.
- `ScoreAdjustment.name` adds `seniority`, `unstated_experience`, `old_posting` (with `title_marker`, `age_days`).
- `ApplicationOut` / `ApplicationUpdate`: `personal_deadline`, `follow_up_on`. `UpcomingDeadlineOut.kind`.
- `ListingOut.job_type` adds `contract`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected |
|---|---|---|
| Senior title, Fresher | "Senior AI/LLM Engineer", bucket 0 | hidden; with "Any": −15 |
| Lead intern | "Team Lead Intern" | not senior |
| Company name | "Associate Engineer" at "Senior Living Co." | not senior |
| L3 | "Software Engineer, L3" | not senior; "L4" is |
| Unstated, Fresher | full-time, no experience stated | −5, explained |
| Unstated internship | internship, nothing stated | level-fit +10, no −5 |
| Old posting | posted 2019 | −10, "Posted 7 years ago", flag on card and page |
| Contract | "Marketing Engineer Contractor", source says internship | `contract` |
| Smart contract | "Smart Contract Developer" | type unchanged |
| City alias | same Source, "bangalore, India" / "bengaluru, India" | one card |
| Satellite | "Thane" / "Mumbai" | two cards |
| Two quick chips | Internship then LinkedIn within 50 ms | both applied |
| Lever bullets | ". Implement SaaS connectors" | a bullet |
| Hide | "Not interested" | card gone, Undo restores; Settings lists it |
| Personal deadline | Saved, deadline in 3 days | dashboard row "Your deadline · in 3 days" |
| Follow-up | Applied, follow up tomorrow | dashboard row "Follow up · tomorrow" |
| Keyword | `q=react` | cards whose title/company/skills say React; counts agree |

## Code Map

- `api/app/modules/listings/{relevance,jobtype,dedupe,description,service,repo,models,schemas}.py` -- seniority, contract, aliases, bullets, quality v2, scoring input.
- `api/app/modules/matching/{scoring,weights,schemas,service,repo,models,router}.py` -- algo 4, seniority filter, dismissals, `q`, new-count, rescore of aged scores.
- `api/app/modules/tracker/{models,schemas,service,repo}.py` -- dates and deadline kinds.
- `api/app/modules/profile/extraction.py` -- word-boundary cut.
- `api/migrations/versions/0026_fresher_polish.py`.
- `web/src/lib/{feed,listing-age,listing-description,skill-profile,tour,tracker,dashboard,levels,listings}.ts` + tests.
- `web/src/components/{feed,listings,tracker,dashboard,tour,ui/toast}` and `app/settings/hidden-jobs`.
- `web/e2e/` -- two quick chips, Not interested + Undo, personal dates, keyword box.

## Tasks & Acceptance

- [x] Spec (this file).
- [x] API: seniority, algo 4, contract, aliases, bullets, quality v2, migration 0026, with tests.
- [x] API: dismissals, keyword search, new-count, deadlines, with tests.
- [x] Web: race fix, search box, Not interested, hidden jobs, dates, dashboard counts, small fixes, helper tests, e2e.
- [x] Prod measurements; CI green.

**Acceptance Criteria:**
- Given the owner's Fresher feed, then no card's title carries a seniority marker, and an unstated or old job scores lower with the reason shown in "Why this score".
- Given two chip clicks 50 ms apart, then the URL holds both changes.
- Given a saved job with a personal deadline or follow-up date in the next 30 days, then the dashboard lists it with its kind.
- Given "Not interested" on a card, then it leaves the feed, its counts and top matches, Undo brings it back, and Settings → Hidden jobs can unhide it.
- Given `q=python`, then only cards matching it show, with matching counts.
- Given a finished refresh, then the dashboard says how many new jobs it brought.

</frozen-after-approval>

## Implementation Notes

- **Seniority.** `relevance.senior_marker(title, company)` reuses the ingest word lists (`_SENIOR`, `HARD_SENIOR`, `JUNIOR_OVERRIDABLE`, `_JUNIOR`, `_INTERN`) with the shared level rule (`relevance._level`; L4 and up in the feed, L3 and up at ingest). The company's name is removed from the title first. Stored as `listings.senior_title` at ingest (`_UPSERT`, authorised writers only, like the title) and by the quality backfill (`QUALITY_VERSION` 2, `repo._quality_pending()`: NULL or older). The filter lives in `matching.repo._filtered` (`hides_senior`: bucket ≤ 1) and its twin `service._level_matches`; the facet experience counts follow because they vary `max_experience_years`.
- **Algo 4** (`matching.scoring`): `ScoringListing` gains `company` and `age_basis` (`COALESCE(posted_at, first_seen_at)`, read by `listings.repo._scoring_columns`); `ScoringProfile.today` (IST) comes from `build_profile`. Order: level fit, experience, seniority, unstated experience, old posting, batch; each cut by what is left. `rescore_outdated` adds `repo.owners_with_unaged_scores` (an algo-4 score above 0 of a Listing now > 90 days old whose breakdown lacks `old_posting`; NULL-safe on the JSON). It still waits for the quality backfill, so everyone is re-scored once, after the v2 refinement.
- **Contract** (`jobtype.title_says_contract`, role phrases only): an intern title wins, then a contract title overrides the source's type; filters read `full_time` as also `contract` (`jobtype.with_contract`); `ListingJobType` in ports (Preferences and a Student's own job keep internship / full-time). LinkedIn's `Contract` maps too.
- **City aliases** (`dedupe.CITY_ALIASES`): rewritten in `location_key` and, in the same order with `regexp_replace(..., 'g')`, in `_location_sql`; the cross-source rule already used the canonical bucket.
- **Not interested** (`matching.models.ListingDismissal`): `repo._listed()` = `_shown` + not dismissed, used by `feed_page`, `count_below`, `scored_listings`, `count_shown` and the duplicate collapse's sibling; the provisional feed drops dismissed ids from `visible_items`. `DELETE` is a 404 unless the caller hid it or can see the Listing (so the isolation suite's 404 rule holds).
- **Keyword search**: `listings.service.keyword_tsquery` (`token:*ABC & …` from `search_tokens`); `FeedFilters.keyword` in SQL, `keyword_ids` (one `repo.keyword_matches` query) for the twin, loaded before the facets and the provisional filter.
- **New count**: `matching.service.new_count` + `repo.count_shown` (the feed's own guard, filters and collapse). Without `since` the baseline is what the next visit will set (`FEED_VISIT_GAP`).
- **Personal dates**: `tracker.service.update_details` (from 2000-01-01 to today + 5 × 366 days); `upcoming_deadlines` emits one row per date with `kind`, sorted by date, title, id, kind.
- **Resume entries**: `profile.extraction.bounded_entry` cuts at a word boundary with "…"; it also runs on the read path (`tidy_entries` in the router), so entries an older release cut mid-word at 300 characters are re-cut when read (no web heuristic needed). The web splits glued words (`lib/skill-profile.splitGluedWords`).
- **Web race fix**: `FeedView.navigate(update)` applies the updater to `latestControls(search, pending, now)`; `pending` is cleared once the URL shows it (`settlePending`) or after 3 s. Every control (chips, switches, selects, the sheet's Apply, Clear, the empty-state buttons, the debounced boxes) sends an updater. The two debounced boxes share `useDebouncedField`.
- **Facets after cards**: `fetchFeed` never asks for counts; `showFirst` starts `fetchFacets` (`facetsQuery`: the same filters, `include_facets`, `limit=1`) once the cards are on screen and merges them into the shown page if no newer first-page fetch started.

## Spec Change Log

- **Seniority penalty for an inferred Fresher.** Algo 3 let an inferred bucket give the bonus only; the seniority penalty (a title signal, not a number) also applies to an inferred Fresher, so a Student on "Any" who is a recent graduate still sees senior roles ranked down. The unstated-experience penalty keeps the algo-3 rule (Preferences bucket only).
- **Personal dates window**: same window as listing deadlines (today … +30 days); an overdue follow-up is not listed.
- **No new schedule row.** The existing hourly `listings.quality_sweep` (…025) and `matching.rescore_sweep` (…026) run the new code after the deploy and pick up the version-1 rows and the algo-3 scores; the old release's sweep sees nothing pending (it asks for `quality_version IS NULL`).
- **Stored mid-word resume cuts** are fixed by the API on read instead of a web heuristic.
- **Intern titles are never senior.** "intern" now also overrides a level suffix ("Data Analyst Intern 4", "SDE Intern II"); hard words ("Senior ... Intern") still count.
- **Trailing-number rule (review of PR #43).** A bare number or roman numeral is a level only right after a role noun ("SDE 3", "Engineer II", "SDE-2") or at the end of the title ("Backend Engineer II (Bangalore)"); never in a range, a count ("3 openings", "2+ years"), after a technology or a name word ("Python 3", "Tier 2 support", "Shift 2"). Ingest's relevance filter shares the rule (`relevance._level`), and "intern" now beats a level there too. "Senior Year", "Final Year" and "Head Office" are not ranks; a company named by one marker word ("Staff") is not stripped. `QUALITY_VERSION` stays 2: the PR was not merged, so no row was refined under the first rule.
- **Contract counts as full-time.** A Student whose Preferences (or the feed's Full-time chip) ask for full-time also gets `contract` Listings, in the candidate pool and the feed's job-type filter (SQL and twin); the facets may still show Contract. An intern title wins over contract ("Intern - 6 month contract"). Only contract role phrases count: "Contractor", "Contractual", "(Contract)", "- Contract", ", Contract", "Contract to hire", "Contract role / position / basis"; never "Contract Management Analyst".
- **Stop-word keywords.** A keyword of only English stop words ("IT", "the") is no longer a 422: each token must match the title or company as a whole word (`\m...\M`, case-insensitive). The web shows any remaining 422 on `q` beside the Keywords box and keeps the cards.
- **Not interested hides the posting.** Hiding one copy hides every copy of the same posting (`dedupe.same_posting_sql`) in the feed, its counts, the new count, top matches and the provisional feed; Settings lists (and unhides) only the copy the Student hid.
- **Glued words.** A single letter before a capital ("eCommerce", "aDashboard") or "Js" after it ("NodeJs") is never split.
- **No alert email change.** There is no alert sender yet (only the `alert_frequency` preference), so the personal dates are not in an email.

## Verification

- **CI**: run 49723596452 on 5a4f845 is green (api with the DB suite, web, OpenAPI client). Run 49721299375 on 7be986b failed 13 tests (algo 3 assertions, `contract`, new fields, the fixture titles "Backend Developer 2..5" reading as level suffixes); all fixed in 5a4f845.
- **Local**: `lint-imports` 9 kept; pure pytest 355 passed (DB tests need CI); web lint, `tsc`, `e2e:typecheck`, `npm test` 300/300 and `npm run build` pass.
- **e2e**: `e2e/fresher-polish.spec.ts` (two quick chips, keyword box with matching results, Not interested + Undo, Settings → Hidden jobs → Unhide, personal dates in the Tracker and on the dashboard, Back to Tracker; every hidden job is recorded and shown again by the test, its afterAll and the global teardown) and the updated feed-ux / save-listing specs run against the live site after deploy.
- **Prod (read-only, `default_transaction_read_only` on)**: owner's Fresher feed at threshold 50 goes from 46 to 36 jobs (2 senior titles; 6 by the unstated −5; 2 by old posting plus unstated); "Any" experience 60 → 47. 51 active senior titles (52 under the first level rule), 4 Listings retyped to contract (6 under the first contract rule), same-source duplicate pairs 35 → 39 with the city aliases. 3 of the 36 remaining are untyped (Lever without a commitment, LinkedIn without employmentType, Greenhouse). Apify cost measured at USD 0.002 per item (4 runs of 100 items at 0.20).
