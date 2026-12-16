---
title: 'Feed UX (v1.0.12)'
type: 'feature'
created: '2026-12-16'
status: 'in-progress'
baseline_commit: '79fdfb9'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/test-reports/e2e-browser-2026-12-15.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-feed-quality.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-multi-source-collection.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-Careerlaunch-2026-11-07/ARCHITECTURE-SPINE.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The 2026-12-15 live audit (UX-2 to UX-5, suggestions 6–10) found four things that slow down the owner, an Indian fresher who opens the feed daily:
- **No description (UX-3).** The listing page has no job text. To judge experience, stack, eligibility or stipend, the Student must leave the app for every job, because pool Listings keep only search lexemes (AD-7).
- **Phone filter bar (UX-2).** On a phone the 11 always-open filter controls fill about 2.5 screens before the first job.
- **Dead controls (UX-4).** "Remote job boards" and "Only my batch (2027)" never change anything for this Student, and chips show no counts, so this only shows after clicking.
- **No delta, no age (suggestions 9, 10).** A daily user mostly wants what is new since yesterday, and a 3-month-old posting looks the same as yesterday's.

**Approach:** Four independent changes:
1. A bounded, cleaned, plain-text description stored at ingest and shown on the listing page.
2. A compact phone bar (search, "Filters (N)", sort) with the full filter set in an accessible sheet.
3. Facet counts on the chips from one extra query over the feed's own scored set; a control whose count is 0 is disabled with a reason.
4. "New since your last visit" from a per-Student visit baseline, plus age, "Posted 30+ days ago" and "Closes soon" flags.

## Boundaries & Constraints

**Always:**
- **Quota first.** Description storage is sized from a read-only prod measurement (below), not guessed.
- **Plain text only.** HTML is turned into text at the adapter (as today); the web renders text nodes only, with no `dangerouslySetInnerHTML`.
- **Terms.** A Source whose terms or legal position do not clearly allow republishing its text gets a short excerpt only (see Decision 2).
- **No re-fetch.** Existing Listings get their description on their next normal collection. No board is fetched just for this, and no backfill job is added.
- **Consistent counts.** Facet counts use the same filters, threshold and duplicate collapse as the cards (the Python twins of the SQL feed).
- **Filters live in URL params** on every screen size. Desktop layout is unchanged.
- **Accessible sheet:** focus trap, Esc closes, labelled title, focus returns to the trigger.

**Ask First:** none (the brief is explicit; the decisions where it left room are below).

**Never:**
- No prod writes outside the deploy's migration. No Apify runs. No migration outbox enqueue.
- No hidden Listings: old postings are flagged, never removed from the feed.

## Measurements (prod, read-only, 2026-12-16)

| What | Value |
|---|---|
| `pg_database_size` | **33 MB** of the 500 MiB quota (7 %); alert at 80 % = 400 MiB |
| `app.listings` total | 14.2 MB for 1,047 rows: heap 1.0 MB, TOAST 5.4 MB, indexes 7.7 MB (GIN `search_doc` 5.9 MB, trigram 0.9 MB) |
| Per Listing, all in | **13.6 KB** (`search_doc` alone averages 4.1 KB, stored uncompressed) |
| Rows by Source (all active) | LinkedIn 626, Greenhouse 164, Ashby 97, SmartRecruiters 66, Lever 59, Himalayas 27, Jobicy 8 |
| Everything outside `listings` | ≈ 20 MB (catalog, `match_scores`, ops, cron, auth) |
| TOAST compression | `pglz` (default); PostgreSQL 17.12 |
| Active Listings first seen or posted > 30 days ago | 250 of 1,044 |
| Listings with a deadline | 0 |

## Storage arithmetic

- **Today's pool at the cap, with no description:** 30,000 × 13.6 KB = 408 MB, + 20 MB = **≈ 428 MB = 86 %** of the quota. The 30k cap is already past the 80 % alert line before any description is stored.
- **A description:** English job text compresses about 45 % under `pglz` (it is compressed automatically: every row is over the 2 KB TOAST threshold because of `search_doc`). 2,500 characters ≈ 1.4 KB stored; a 500-character excerpt ≈ 0.5 KB (too small to compress). With today's mix (60 % LinkedIn excerpts, 40 % full) the average is ≈ 0.9 KB; the worst case (all full) is 1.4 KB.
- **At 30k:** + 27 MB (mix) to + 42 MB (worst) → 455–470 MB = **91–94 %**. Not affordable.
- **Decision: `LISTING_POOL_CAP` 30,000 → 20,000** (config default and `render.yaml`). At 20k: 20,000 × (13.6 + 1.4) KB = 300 MB + 20 MB = **≈ 320 MB = 64 %** in the worst case, leaving 80 MB under the alert line for score growth. The pool holds 1,047 today (about 5 % of the new cap), so eviction behaviour does not change now.
- **Description cap: 2,500 characters** (excerpt 500). A 4,000-character cap would add 2.2 KB per row (+44 MB at 20k, 344 MB = 69 %); 2,500 keeps the requirements section of almost every posting (Decision 3) with margin.
- **No index** on the description, and no change to `search_doc` (search keeps reading lexemes).
- The daily `listings.quota_check` keeps alerting at 80 %.

## Decisions

1. **Storage.** Two nullable columns: `listings.description text` (CHECK `char_length <= 2500`) and `listings.description_trimmed boolean` (true when the stored text is shorter than the source's). Deferred in the ORM, so browse, search and the feed never load it. Only the listing detail reads it. Manual Listings keep their own `private_description` and never fill this column.
2. **Terms per Source** (re-checked against spec-multi-source-collection):
   - **ATS boards** (Greenhouse, Lever, Ashby, SmartRecruiters, Workable): public job-board APIs built for showing the jobs on other sites. Full description (bounded).
   - **Remote OK, Himalayas, Jobicy:** their terms ask for a visible, followed link back and the original Apply URL; Himalayas also says "show the jobs only on our own site". Showing the text with the existing attribution link is the use they describe. Full description (bounded), with "Full description on <source>" linking to the aggregator page (`attribution_url`).
   - **LinkedIn:** collected by scraping through Apify; LinkedIn's terms forbid scraping and copying its content, and the text would be shown to other Students in the shared pool. **Excerpt only: 500 characters**, preferably the requirements section, labelled "Excerpt", with "Full description on LinkedIn". This is the same reasoning AD-7 used for all Sources; this release amends AD-7 for the others.
3. **Bounding** (`listings/description.py`, pure):
   - Normalise: control characters out, bullets (`•`, `-`, `*`, `·`, `▪`, `●`, `◦`) at a line start become `• `, blank-line runs collapse to one, lines are trimmed.
   - Under the cap: kept whole.
   - Over the cap: find the requirements section(s) by heading ("Requirements", "Qualifications", "What you'll need", "What we're looking for", "Who you are", "You have", "Must have", "Skills required", "Eligibility", "Minimum/Basic/Preferred qualifications", "About you", "Desired profile"…). Keep a short lead (the first paragraph, at most 400 characters) and then those sections; cut at a line or sentence end, ending with "…". Without a heading: the start of the text, cut the same way.
   - The adapters now keep list items as `• ` lines and keep Lever list and SmartRecruiters section headings, so bullets and headings survive.
4. **Refresh rule.** An authorised refresh with a non-empty description replaces both columns; a thinner scrape keeps them (the existing `_AUTH` rule). A non-contributing collector never writes them.
5. **API.** `GET /listings/{id}` returns `ListingDetail` = `ListingOut` + `description` (string or null) + `description_kind` (`full`, `trimmed`, `excerpt` or null).
6. **Web detail page.** Paragraphs and `• ` lines render as `<p>` and `<ul><li>`; text nodes only. Collapsed to about 12 lines with "Show more / Show less" when longer. The Student's matched skills are highlighted (`<mark>`) by whole-word, case-insensitive label match (the breakdown is already loaded on that page). "Full description on <source>" links to the aggregator page or the Apply URL. With no stored text: "Description not saved yet. Open it on <source>."
7. **Phone filter sheet.** Below `md` (768 px) the bar is: search/location input, "Filters (N)" button (N = active filters other than sort), sort select. The button opens a Radix Dialog sheet (`@radix-ui/react-dialog`, already a dependency) holding every filter. Changes are staged in the sheet and written to the URL on **Apply**; **Clear** resets the staged filters; Esc or the close button discards. From `md` up the existing bar renders unchanged.
8. **Facet counts.** `GET /feed?include_facets=true` (first page only) adds `facets`:
   - `source_kinds` {ats, aggregator, linkedin}, `job_types` {internship, full_time}, `experience` {any, 0, 1, 2, 3}, `remote`, `batch_named`, `new`.
   - **Meaning:** each count is the number of cards the feed would show if that one control were set to that value, with every other active filter, the threshold rule (or "show below") and the duplicate collapse unchanged. `batch_named` is how many of the current cards name a graduation batch (the batch toggle can only act on those). `new` is how many current cards are new since the last visit.
   - **How:** one extra query loads the Student's whole visible, scored set (stored: ≤ 500 candidates + manual; provisional: the scored candidates), then the existing Python twins (`matches_filters`, `collapse_duplicates`) count each value. About 15 passes over ≤ 500 rows in memory: well under 10 ms.
   - **Web:** chips show "(n)"; a chip, toggle or option whose count is 0 and that is not currently on is disabled, with a tooltip/description such as "No jobs from remote job boards in your feed yet" or "No job in your feed names a graduation batch yet". An active control is never disabled, so it can always be turned off.
9. **New since your last visit.**
   - `match_state` gains `feed_last_visit_at` and `feed_new_since` (owned by matching; one row per Student).
   - `GET /feed?record_visit=true` (sent by the feed page on its first page only) runs one upsert: if the last visit is more than **30 minutes** ago, `feed_new_since := feed_last_visit_at`; then `feed_last_visit_at := now()`. The first visit ever sets both to now, so nothing is "new" on a first visit. Within a session the baseline stays fixed, so badges survive reloads and filter changes.
   - A visit is recorded only when the Student has a scoring setup (else `match_state` would gain a row and pull them into recompute sweeps).
   - The response carries `new_since`; a card is "New" when `first_seen_at > new_since`. `new_only=true` filters to those (SQL and Python twin). The page shows "N new since your last visit" with a "New only" toggle.
10. **Age flags** (web, `lib/listing-age.ts`, pure): the age is `posted_at`, else `first_seen_at` ("Posted 3 days ago" / "Seen 3 days ago"). Older than 30 days: an amber "Posted 30+ days ago, may be closed" flag. Not hidden or re-sorted. **Closes soon:** a deadline within 7 days shows "Closes in N days" (0 deadlines exist today; the rule is ready). Unseen expiry has no reliable per-Listing "close date", so it is not shown.

## Data model

Migration `0025_feed_ux`:

| Change | Rule |
|---|---|
| `listings.description text` | NULL = not saved; CHECK `char_length(description) <= 2500` |
| `listings.description_trimmed boolean` | NULL with no description |
| `match_state.feed_last_visit_at timestamptz` | NULL = never opened the feed |
| `match_state.feed_new_since timestamptz` | the "new" baseline for the current visit |

All nullable without defaults: metadata-only. No schedule row, no job, nothing enqueued.

## API changes

- `GET /listings/{id}` → `ListingDetail` (adds `description`, `description_kind`).
- `GET /feed`: new query params `include_facets`, `record_visit`, `new_only`; new response fields `facets` (null unless asked, first page only) and `new_since` (null before any visit).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected |
|---|---|---|
| Short text | Greenhouse, 1,800 chars | stored whole, kind `full` |
| Long text | Ashby, 9,000 chars with "Requirements" | lead + requirements ≤ 2,500, kind `trimmed` |
| LinkedIn | 4,000 chars | ≤ 500-char excerpt, kind `excerpt` |
| HTML | `<script>`, `<li>` | script dropped; `• ` lines |
| Refresh thinner | later scrape with no description | text kept |
| Old row | no description | "Description not saved yet. Open it on Greenhouse." |
| Facet 0 | no aggregator Listing | "Remote job boards" disabled + reason |
| Active 0 | chip on, count 0 | still enabled |
| First visit | no `feed_last_visit_at` | `new_since` = now, 0 new |
| Same session | reload after 5 min | same `new_since` |
| Next day | last visit yesterday 21:00 | `new_since` = yesterday 21:00 |
| Old posting | posted 45 days ago | flag shown, card kept |
| Unknown post date | first seen 40 days ago | "Seen 40 days ago" + flag |

## Code Map

- `api/app/modules/listings/description.py` -- NEW: `bound_description(source, text)`.
- `api/app/adapters/job_boards/{text,ats}.py` -- bullets and section headings kept.
- `api/app/modules/listings/{models,repo,service,schemas,router}.py` -- columns, upsert, detail DTO.
- `api/app/modules/matching/{models,repo,service,schemas,router}.py` -- visit upsert, `new_only`, facets.
- `api/app/core/config.py`, `render.yaml` -- `LISTING_POOL_CAP` 20000.
- `api/migrations/versions/0025_feed_ux.py` -- the four columns.
- `web/src/lib/{listing-description,listing-age,feed-facets}.ts` + tests -- pure helpers.
- `web/src/components/feed/*`, listing detail page -- the sheet, counts, badges, description.
- `web/e2e/` -- updated selectors, phone sheet, description section.

## Tasks & Acceptance

- [x] Spec (this file).
- [x] Description: bounding helper, adapters, migration, upsert, detail API, with tests.
- [x] Facets and new-since: matching changes, with tests.
- [x] Web: description section, phone sheet, chip counts and disabled reasons, New / age flags, helper tests, e2e.
- [x] Prod measurements; CI green (run 49684998032 on `81ff958`: api, web, OpenAPI client).

**Acceptance Criteria:**
- Given a collected ATS or aggregator posting, then its listing page shows its cleaned text (≤ 2,500 chars) with paragraphs and bullets, Show more, and a "Full description on <source>" link; a LinkedIn posting shows at most a 500-character excerpt.
- Given a Listing collected before this release, then the page says the description is not saved yet and links to the source.
- Given a 412 px phone, then the first job card is reachable within about one screen, and every filter is in the "Filters (N)" sheet, which traps focus and closes on Esc.
- Given the owner's feed, then each chip shows its count, and "Remote job boards" and "Only my batch" are disabled with a reason while nothing would match.
- Given a second visit the next day, then Listings first seen since the first visit carry "New", the page says how many, and "New only" shows just them; on a first visit nothing is "New".
- Given a Listing posted more than 30 days ago, then its card says so and it is still shown.

</frozen-after-approval>

## Implementation Notes

- **Description** (`listings/description.py`). Bullets (`-`, `*`, `·`, `1.` …, a bullet glyph alone on its line) become `• `; a blank line between two bullets is dropped (`</li><li>`). A section runs from its heading to the next real heading (a known section name, or a short line ending with `:` and nothing after it; see the review round in the change log). The adapters now emit `<li>` as `• ` and keep Lever list headings and SmartRecruiters section titles. The upsert writes `description`/`description_trimmed` only for an authorised writer with a non-empty description (`:kept_description`), next to the existing `_AUTH` rule.
- **Detail API.** `getListing` returns `ListingDetail`; `repo.get_visible(with_description=True)` undefers the two columns. Browse, search and the feed never load them.
- **Facets** are computed in `matching.service.feed_facets` with the Python twins over `repo.scored_listings` (ready) or the provisional scored set. One count per control value (about 15 passes); measured **12 ms** for the owner's 351 scored Listings.
- **Visits.** `repo.record_feed_visit` is one upsert with `now()`, in a savepoint with a 200 ms `lock_timeout`; the router commits it before reading the feed (see the review round in the change log). `new_only` before any visit uses "now" as the baseline (nothing is new).
- **Web.** `lib/feed-facets.ts`, `lib/listing-age.ts`, `lib/listing-description.ts` (all tested with `node --test`). `components/ui/sheet.tsx` wraps Radix Dialog. The desktop controls sit in `hidden md:contents` wrappers, so one location box and one sort serve both layouts and test ids stay unique; the sheet's copies use `feed-sheet-*` ids and exist only while it is open. A dead chip uses `aria-disabled` (still focusable, `title` and an `sr-only` reason); a dead switch is `disabled` with the reason in its label. The sheet's counts are those of the applied filters (it stages changes without refetching).
- **AD-7** in the architecture spine is amended in place.

## Spec Change Log

- Counts in the phone sheet describe the applied filters, not the staged ones (no refetch while the sheet is open).
- The age line shows on feed cards (the page passes its clock); browse and search cards are unchanged.

**Review round (PR #41), 2026-12-16:**
- **Trimmer reworked.** A section ends only at a real heading: a known section name (requirements, responsibilities, benefits, about, EEO …) or a short line ending with `:` and nothing after it, judged past `html_to_text`'s blank lines; "Label: value" lines are content. A requirements section needs a 150+ char body. Over 2,500: requirements first, then the other sections in original order until the budget is spent (a section that does not fit is cut at a boundary when 200+ chars remain), assembled in original order; never a bare heading (falls back to a plain cut). The 500-char excerpt is the requirements when they fit, else the start of the text. Cleaning removes only ZWSP, word joiner, BOM and soft hyphen (ZWJ/ZWNJ stay), a doubled bullet marker, Markdown `**` and heading `#`.
- **Excerpt is the default.** `FULL_TEXT_SOURCES` (5 ATS + 3 aggregators) replaces `EXCERPT_SOURCES`; any other Source, including a future one, gets the excerpt. A test checks every seeded Source is classified.
- **Greenhouse** lists with `?content=true` (one call per board instead of a detail call per kept posting). Largest boards measured 0.6–10.9 MB, under the 20 MiB cap. On `too_large` the client falls back to the plain list and the existing capped detail path. **Deviation:** the fallback does not prefer postings whose stored description is NULL (that needs a DB read inside the adapter's detail loop); with `content=true` it has not been needed on any measured board.
- **"New" = `GREATEST(first_seen_at, first_scored_at)`.** `match_scores.first_scored_at` (0025) is set on insert and kept on update; SQL (`repo.new_at_sql`), the Python twin (`service.new_at`) and the web (`isNewSince`, from `FeedItem.first_scored_at`) agree. Rows stored before 0025 read as `first_seen_at`.
- **Visit write** moved out of the feed read: the router calls `service.record_feed_visit` and commits at once; it runs in a savepoint with a 200 ms `lock_timeout` and is skipped on timeout (the stored baseline is read instead). Kept on `match_state` (no new table) because the write is now a short separate transaction. No visit is recorded while the feed has no stored scores (provisional), so the baseline does not jump to "now" before scores exist.
- **The cursor carries `new_since`**, so Load more keeps page 1's baseline.
- **The web records one visit per page load** (module state, so filters, sort, the location debounce, Back and Refresh never record), and caches the ready feed's counts per query in the page load (cleared on Refresh, a threshold save or Try again) instead of skipping them on location refetches.
- **Facet semantics.** Multi-select groups (Source kinds, job types): an off value counts the current selection plus that value; an on value counts its own cards. Single-choice controls count that choice. `facets_approximate` (provisional): counts shown as `~N`, nothing disabled. In the phone sheet counts are hints only (nothing disabled). **Deviation:** the web keeps its own Source-kind lists (`ATS_SOURCES`, `AGGREGATOR_SOURCES`) instead of reading `Source.kind` from `/listings/sources`: the feed's `source` filter takes ids, and loading the Source list on every feed open costs a request for no visible gain; the API test `test_sources_endpoint_lists_kinds_and_attribution` and the DB facet test pin the same mapping.
- **Phone sheet:** "Show all levels" added; closes when the window crosses `md`; opening pushes a history entry, so the phone's Back closes it.
- **Ages:** calendar days in Asia/Kolkata on the web (age labels and "Closes soon"); the age label and the old flag show together; the flag reads "Posted/Seen 30+ days ago, may be closed". Deadline expiry in the API compares with today in IST (`local_day`), not `CURRENT_DATE`.
- **Skill highlighting:** "C" and "R" as written, short or ambiguous labels (≤2 chars, Go, Excel, Express) case-sensitive, a version digit after `C++`/`C#`, nothing inside URL-like tokens, and "C" never matches inside "C++".
- **0025:** `lock_timeout` 5 s; the CHECK is added `NOT VALID` then validated.
- **E2E:** a suite fixture strips `record_visit` from every feed request; the one visit test (`@records-visit`) runs only with `E2E_RECORD_VISIT=1`, because restoring the account's baseline needs SQL. The banner button is `feed-new-only-banner`.

## Verification

**Prod, read-only (2026-12-16), with this branch's code:**
- DB 33 MB of 500 MiB; `listings` 14.2 MB for 1,047 rows (13.6 KB each); arithmetic above.
- **Owner's facets** (Preferences: threshold 70, Experience Any, batch 2027, no level filters):
  - at the threshold: 12 cards; Company sites 3, **Remote job boards 0**, LinkedIn 9; Internship 7, Full-time 5; Fresher 10, up to 1 yr 11, 2 yrs 12, 3 yrs 12; Remote 1; hide unstated 10; **batch_named 0** (Only my batch disabled).
  - with "show below": 335 cards; Company sites 219, **Remote job boards 0**, LinkedIn 119; Internship 30, Full-time 184; Fresher 131; Remote 20; stated 245; **batch_named 0**.
  - So "Remote job boards" and "Only my batch" are disabled with their reasons, as the audit asked.
- **Old postings:** 250 of 1,044 active Listings (24 %) and 140 of the owner's 351 scored ones are posted or first seen more than 30 days ago (every row has `posted_at`).
- **Descriptions:** 0 stored today; they fill on each Source's next normal pass (boards every few hours, aggregators every 12 h, LinkedIn on the next Apify run). Expected at today's 1,047 rows: ≈ 0.9 MB.
- **Trimmer on live jobs (review round, read-only public HTTP, 668 postings: Greenhouse 6 boards with `content=true`, Lever 5, Ashby 5):** source text p50 6,182 / p90 10,119 / max 17,732 chars; stored p10 2,187 / p50 2,400 / p90 2,489 / max 2,500 (mean 2,360; Greenhouse mean 2,349, Lever 2,313, Ashby 2,397); 97 % trimmed; none of the trimmed ones under 500 chars; a requirements section found in 70 %, and kept in the stored text in 166 of 166 sampled. Excerpt (500) p50 375, max 499. Storage at 20,000 rows ≈ 2,360 chars × 20k ≈ 47 MB raw, about half after TOAST compression, inside the arithmetic above.
- **Greenhouse `content=true` sizes:** databricks 8.7 MB, stripe 5.8, airbnb 2.4, anthropic 10.9, cloudflare 10.0, datadog 5.0, gitlab 3.6, robinhood 2.4, okta 4.4, mongodb 5.2, elastic 5.9, pinterest 1.7, coinbase 2.5, reddit 2.3, instacart 1.3, hubspotjobs 0.6 (plain lists 0.13–0.68 MB). All under the 20 MiB cap; bodies over 6 MiB go through the `BodyGate` one at a time.
- **Checks (local):** `pytest` pure suites (description, facets, adapters, levels, feed quality) pass; `lint-imports` 9 kept; web `lint`, `tsc`, `e2e:typecheck`, `npm test` (283 + new) and `npm run build` pass. The DB suite and schema check run in CI (Docker is unavailable locally).
