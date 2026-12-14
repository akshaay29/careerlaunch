---
title: 'Multi-source collection: company career boards and remote-job aggregators'
type: 'feature'
created: '2026-12-14'
status: 'in-progress'
baseline_commit: '3cd8d99'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-2-1-shared-listing-pool-source-adapter-and-browsing.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-2-3-collect-linkedin-listings-on-a-schedule.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-2-5-expire-evict-and-take-down-listings.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-refresh-now-and-remote-search.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The feed only has LinkedIn Listings, and only for Students who connected their own Apify key. Students without a key see an empty or thin pool. Companies post a lot of student-relevant roles on their own career boards and on remote-job aggregators. Those are free, public sources, and we never read them.

**Approach:** Phase 1 has the System collect free public sources centrally into the shared pool, with no Student key and no cost to Students:

- **Company career boards** on public ATS job-board APIs: Greenhouse, Lever, Ashby, SmartRecruiters and Workable. A curated, verified registry covers big tech, global startups and AI labs, Indian startups and companies, and remote-first companies.
- **Remote-job aggregators** with public APIs whose terms allow this use.

The pool must stay small and useful for the target user. That user is an Indian student looking for an internship or entry-level tech role (software, backend, frontend, full stack, mobile, AI/ML, data, devops, cloud, security, QA), in India in any work mode or remote worldwide.

**Honest scope:** We cannot cover "all possible companies". Workday, Oracle/Taleo, iCIMS, SuccessFactors, Darwinbox, Keka and custom career sites have no public job-board API, and they are out of scope. That includes most Indian unicorns and the biggest tech companies: Google, Microsoft, Amazon, Meta, Apple, Flipkart, Zomato, Zerodha, Postman, BrowserStack and Zepto. The registry covers what is reachable and grows through an admin script.

## Boundaries & Constraints

**Always:**
- **System only:**
  - Collection runs as the System: `collected_by` NULL and `owner_id` NULL, so everything goes into the shared pool.
  - No Student data is used or sent.
  - Requests send a descriptive User-Agent with no personal data: `CareerLaunchBot/1.0 (+https://getcareerlaunch.vercel.app)`.
- **Raw payloads are never stored.** Adapters map each posting to a `ListingDraft`. As before, the description is used only for skills and search lexemes and is never stored or logged.
- **Through ports:**
  - `app/ports/job_board.py` defines the `JobBoardClient` port.
  - The `app/adapters/job_boards/` package implements it with httpx.
  - `listings` reaches it only through the port, and import-linter contracts stay green.
- **Polite HTTP:**
  - Timeouts: connect 10 s, read 20 s.
  - Response-size cap: `BOARD_MAX_RESPONSE_BYTES`, 20 MiB (OpenAI's Ashby board alone is about 15 MB), streamed and aborted over the cap.
  - Two retries with exponential backoff on network errors, 5xx and 429. `Retry-After` is honoured up to 30 s.
  - Concurrency: at most `BOARD_CONCURRENCY` (3) boards at once.
  - Workable boards run one at a time, at least `WORKABLE_SPACING_SECONDS` (10 s) apart, because Workable rate-limits hard.
  - Each aggregator is called at most every 12 h.
- **Relevance filter at ingest.** A posting is kept only when all three tests pass:
  - **Tech:** the title matches a tech keyword.
  - **Seniority:** no senior marker in the title.
  - **Location:** India (any work mode), or remote that is worldwide, APAC, Asia or India friendly.

  The keyword lists are module constants in `listings/relevance.py`. Rejections are counted per reason (`not_tech`, `too_senior`, `location`) in the run's ops event.
- **Registry as data:**
  - The `app.company_boards` table is seeded by a migration from the checked-in `api/app/modules/listings/data/company_boards.json`.
  - `api/scripts/add_company_board.py` verifies a board live and adds it to the DB and/or the JSON.
  - A board that fails `BOARD_DISABLE_AFTER_FAILURES` (5) consecutive passes is auto-disabled, with the last error kept.
- **Kill switches:**
  - `BOARD_COLLECTION_ENABLED` and `AGGREGATOR_COLLECTION_ENABLED` are settings, default `true`.
  - Every provider has an `app.sources` row whose `enabled` flag gates it.
  - Every board has its own `enabled` flag.
  - A disabled job records `listings.collect_skipped` and does nothing else.
- **Fits the drain:**
  - A board job processes at most `BOARD_BATCH_SIZE` (40) boards and stops starting new boards after `BOARD_JOB_BUDGET_SECONDS` (90 s).
  - It then re-enqueues itself with an id cursor, so each job ends well inside the 240 s drain timeout and in modest memory.
  - Board status is committed per board.
  - Kept drafts go to `ingest_drafts` once per job: one `ListingsIngested`, so Students are marked stale once per job and not once per board.
- **Idempotent keys:**
  - Schedule-started jobs use the scheduler's key.
  - Continuations use `listings.collect_boards:pass:<pass_id>:<after_id>`.
  - A repeated job re-fetches the same boards, and the upsert makes that a no-op.
- **Cross-source dedupe:**
  - Each Listing gets a `fingerprint`, built from the normalized company, the normalized title and a coarse location bucket.
  - The comparison is only against active shared-pool Listings from another Source.
  - Within a Source, dedupe stays on `(source, source_job_id)`.
  - Precedence: ATS (3) > aggregator (2) > LinkedIn (1). Manual Listings never take part.
- **Expiry never punishes a failing source:**
  - A board or aggregator Listing expires as unseen only when both hold:
    - it was last seen more than N days ago;
    - its Source has had at least M *successful* passes since, the oldest of them within those N days.
  - A failed pass never counts.

**Ask First:** none. The user approved this spec up front. The decisions are recorded below.

**Never:**
- No Student Apify key or cost.
- No scraping of HTML career pages.
- No Source whose terms forbid this use.
- No stored descriptions or raw payloads.
- No fuzzy title merging that could merge different roles. Normalization is conservative, see Notes.

## Source research (2026-12-14, real calls)

### Included

| Source id | Endpoint | Terms / limits | Decision |
|---|---|---|---|
| `greenhouse` | `GET boards-api.greenhouse.io/v1/boards/{token}/jobs` (list, no content) + `/jobs/{id}` (detail, only for kept jobs) | Public Job Board API, no key, documented for public consumption. No published rate limit: ~21k probe requests at concurrency 5 drew no 429. | Include |
| `lever` | `GET api.lever.co/v0/postings/{company}?mode=json` | Public Postings API, no key. Slugs are case-sensitive. Slow (~1.8 s per request). | Include |
| `ashby` | `GET api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=false` | Public posting API, no key; `isListed`, `isRemote`, `employmentType` (Intern…). | Include |
| `smartrecruiters` | `GET api.smartrecruiters.com/v1/companies/{id}/postings?limit=100&offset=` + `/postings/{id}` (detail, kept only) | Public Posting API, no key. An unknown id returns 200 with `totalFound` 0, so verification needs at least 1 job and a name match. | Include |
| `workable` | `GET apply.workable.com/api/v1/widget/accounts/{sub}?details=true` (public widget) | No key. Aggressive 429s even at about 0.5 requests/s, so boards run serially 10 s apart. The `POST /api/v3/accounts/{sub}/jobs` endpoint also works but is undocumented. | Include (7 boards) |
| `remoteok` | `GET remoteok.com/api` (about 100 latest jobs) | Body `legal`: "link back (with follow, and without nofollow!) to the URL on Remote OK and mention Remote OK as a source… If you do not we'll have to suspend API access." The logo needs written permission. | Include. The Listing `url` is the Remote OK URL, the badge reads "via Remote OK", and the link is followed, with no `rel="nofollow"`. Polled every 12 h. |
| `himalayas` | `GET himalayas.app/jobs/api/search?country=India&sort=recent&page=N` and `?worldwide=true&q=…` (20 per page) | https://himalayas.app/api. No key; key-less requests get "lower limits", and responses are cached for an hour or more. API terms: use `applicationLink` unchanged for Apply, show a visible link to Himalayas as the source, show the jobs only on our own site, don't pass them on to other boards, aggregators or Google Jobs, and remove jobs once they expire. | Include. `url` = `applicationLink`, badge "via Himalayas", no JobPosting structured data, unseen expiry. At most 2 queries × 5 pages every 12 h. |
| `jobicy` | `GET jobicy.com/api/jobs?count=100&geo=…&industry=…` (unified endpoint; v2 is legacy) | https://jobi.cy/apidocs. "Please ensure Jobicy is clearly credited with a direct link to the source, and all application buttons redirect to the original job URL provided." Rate limit 30 requests/s per IP. The window is the last 7 days. | Include. `url` = Jobicy URL, badge "via Jobicy". |

### Excluded

| Source | Why |
|---|---|
| Remotive (`remotive.com/api/remote-jobs`) | Its legal notice says: "Displaying our jobs in order to collect signups/email addresses to show a listing constitutes a breach of our terms of services." CareerLaunch's feed is behind sign-up. It also forbids submitting jobs to third-party sites. Excluded. |
| Arbeitnow (`arbeitnow.com/api/job-board-api`) | The terms ask commercial users to "get in touch and propose a monthly fee". The content is almost entirely German and European on-site jobs: 15 of 300 were remote, and none were in India. That is low value and the terms are ambiguous, so it is excluded. |
| Workday, Taleo, iCIMS, SuccessFactors, Darwinbox, Keka, custom sites | No public, unauthenticated job-board API. Scraping HTML is out of scope. |

## Registry (company boards)

`company_boards.json` holds 639 boards. Each was verified live on 2026-12-14 with an HTTP 200, a parseable JSON body and a name check. 594 of them had at least one open job, 217 had India-located jobs (about 2,990 in total) and 455 had remote jobs.

- **By ATS:** greenhouse 269, ashby 260, lever 82, smartrecruiters 21, workable 7.
- **By category:** startup 277, big 187, remote_first 113, indian 62.

The Indian count is limited by the ATS reality described under Honest scope. Many companies with large India engineering offices sit under big or startup.

Table `app.company_boards` (owned by `listings`, global, with RLS):

| Column | Type and rule |
|---|---|
| `id` | bigint identity PK; it is the cursor |
| `ats` | text; must be one of the 5 sources' ids (FK to `sources`) |
| `slug` | text, 1–200 characters, case preserved |
| `company_name` | text, 1–200 characters |
| `category` | one of `big`, `startup`, `indian`, `remote_first` |
| `enabled` | bool, default true |
| `last_ok_at` | timestamptz |
| `last_error` | text, at most 200 characters: an error kind, never a body |
| `consecutive_failures` | int ≥ 0 |
| `created_at` | timestamptz |

`(ats, slug)` is unique.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error handling |
|---|---|---|---|
| Board pass | 639 enabled boards, schedule due | Jobs of up to 40 boards and about 90 s each chain through the pass. Each board updates `last_ok_at` or the failure count. Kept drafts are ingested once per job. Each job writes one `listings.boards_collected` ops event (counts). The last job closes the pass rows. | A job killed mid-way is retried by its retry policy from the same cursor (idempotent). |
| Board 404 / timeout / oversized / bad JSON | One board | `consecutive_failures += 1` and `last_error` = kind (`http_404`, `timeout`, `too_large`, `bad_payload`…). Other boards continue. | After 5 in a row, `enabled=false` and `boards_disabled` +1. |
| 429 / 5xx | Any source | Two retries with backoff (Retry-After ≤ 30 s). Then it counts as a board failure. | Never raises out of the job. |
| Senior / non-tech / US-only | "Senior Backend Engineer", "Account Executive", "Software Engineer – Remote (US)" | Not kept. Counted under `too_senior`, `not_tech` or `location`. | — |
| Kept | "Software Engineer Intern – Bengaluru", "Backend Developer (Remote – Worldwide)", "ML Engineer I, India" | Kept. Internship-type text → `job_type` internship. An ATS employment type, when present, wins. | — |
| Remote flag | Ashby `isRemote`, Lever `workplaceType=remote`, SR `location.remote`, Workable `telecommuting`, Himalayas/Jobicy/RemoteOK (all remote) | `location_raw` contains "Remote", so the feed's remote heuristic matches. | — |
| Cross-source duplicate | A LinkedIn pool Listing exists, and Stripe Greenhouse yields the same company, title and location bucket | The ATS Listing is created. The unpinned LinkedIn Listing is marked expired (superseded). A later LinkedIn re-collect of it is treated as a duplicate: the ATS Listing's `last_seen_at` is touched and the LinkedIn row stays expired. | A pinned (tracked) Listing is never superseded. |
| Lower precedence arrives | An ATS Listing exists, and an aggregator yields the same fingerprint | No new Listing. The ATS Listing's `last_seen_at` is touched and `duplicates` +1. | — |
| Same source repeat | Same `(source, source_job_id)` | Upsert, as today. | — |
| Pass failed | Most boards of a Source fail, e.g. network down | The pass row for that Source is `succeeded=false`. Nothing of that Source expires because of it. | — |
| Unseen expiry | Board Listing not seen for > `BOARD_UNSEEN_DAYS` (4) and the Source had ≥ `BOARD_UNSEEN_PASSES` (2) successful passes since, the oldest within the window | `expired_at` is set and counted in `listings.expired` as `unseen`. | Pinned Listings never expire. |
| Kill switch | `BOARD_COLLECTION_ENABLED=false`, or `sources.enabled=false` for `lever` | The job records `listings.collect_skipped` (`disabled`), or skips the Lever boards only. | — |
| Feed source filter | `GET /api/v1/feed?source=greenhouse&source=lever` | Only Listings from those Sources. | An unknown `source` → 422. |
| Pool cap | Active > `LISTING_POOL_CAP` | The existing `listings.evict` deletes the lowest relevance, then the oldest `last_seen_at`, whatever the Source. Pinned Listings are never evicted. | — |

## Code Map

- `api/app/ports/job_board.py` -- NEW port: `Board` (with the registry `category`), `Posting` (draft + remote flag + entry-level hint + `needs_detail`), `BoardPage` (a possibly partial board read: `complete`, the board's own `company_name`), `BoardFetchError(kind)`, `TRANSIENT_ERRORS`, the `JobBoardClient` protocol, and the `install_job_board_client` / `get_job_board_client` wiring.
- `api/app/adapters/job_boards/` -- NEW: `http.py` (capped, retried, same-host-redirect-only JSON fetch and the `BodyGate` that reads a large body alone), `ats.py` (Greenhouse, Lever, Ashby, SmartRecruiters and Workable URL builders and mappers), `aggregators.py` (remoteok, himalayas, jobicy), `client.py` (`HttpJobBoardClient`, `from_settings`), `text.py` (HTML to text, caps).
- `api/app/modules/listings/places.py` -- NEW: Indian cities (aliases to one canonical name) and states, shared by relevance and fingerprint.
- `api/app/modules/listings/relevance.py` -- NEW: keyword constants and `rejection(title, location, *, remote, entry_level, india_board) -> reason | None`.
- `api/app/modules/listings/fingerprint.py` -- NEW: `normalize_company`, `normalize_title`, `location_bucket`, `fingerprint`, `SOURCE_PRECEDENCE`, `precedence`.
- `api/app/modules/listings/collection.py` -- NEW: board passes and the aggregator run; it calls `service.ingest_drafts`.
- `api/app/modules/listings/{models,repo,service,tasks,router,schemas}.py` -- `CompanyBoard` and `SourcePass` models; fingerprint dedupe in `_upsert`; the expiry extension; new tasks `listings.collect_boards` and `listings.collect_aggregators`; `GET /api/v1/listings/sources`; `ListingOut.attribution_url`.
- `api/app/core/jobs.py` -- `drain_time_left()`: what is left of the running drain, so the board job sizes its budget to fit.
- `api/app/modules/matching/{router,service,repo}.py` -- the feed's repeatable `source` filter.
- `api/migrations/versions/0022_multi_source.py` -- the `sources` rows, `company_boards` (seeded from the frozen snapshot `api/migrations/data/0022_company_boards.json`), `source_passes`, the `listings.fingerprint` column and index, and two global schedules.
- `api/scripts/add_company_board.py`, `api/scripts/dry_run_sources.py` -- admin and dry run.
- `web/` -- source badge (feed card, listing detail, dashboard top matches), the Source filter chips (`src`), helpers and tests.
- `README.md` -- Sources, terms and attribution, adding a board, kill switches.

## Tasks & Acceptance

- [ ] Port + adapters, with fixture tests per provider: shapes captured on 2026-12-14 and trimmed.
- [ ] Relevance filter, with a matrix test.
- [ ] Fingerprint + cross-source dedupe, with precedence tests.
- [ ] Migration 0022: sources, the registry seed, `source_passes`, the fingerprint column and the schedules. Tested by a migration test.
- [ ] Board pass job: batching, cursor, time budget, auto-disable and ops counts, tested with mocked HTTP. Aggregator job: tested the same way.
- [ ] Expiry extension, with tests.
- [ ] Feed `source` filter, the sources endpoint and the OpenAPI update. Isolation route enumeration updated.
- [ ] Web: badge, filter chips, helpers and tests.
- [ ] README; admin script; dry-run script.

**Acceptance Criteria:**
- Given the boards are enabled, when the daily board pass runs, then each job handles at most 40 boards in at most about 90 s plus the slowest in-flight board, and re-enqueues with a cursor until all enabled boards are done.
- Given a posting fails the relevance filter, then it is not stored and is counted under its reason in `listings.boards_collected` or `listings.aggregators_collected`.
- Given the same job on LinkedIn and on a company board, then the feed shows one active Listing, the ATS one.
- Given a Source's pass failed, then no Listing of that Source expires because of it.
- Given a feed request with `source=greenhouse`, then only Greenhouse Listings are returned, and an unknown source is a 422.
- Given an aggregator Listing, then the card shows "via <Aggregator>" with a followed link to the source URL.

</frozen-after-approval>

## Implementation Notes

### Relevance rules (`listings/relevance.py`)

- **Tech** (title, case-insensitive, word-bounded): `software, sde, swe, engineer, engineering, developer, programmer, backend, back-end, frontend, front-end, full stack, fullstack, full-stack, mobile, android, ios, web, ai, ml, machine learning, deep learning, data, analytics, devops, sre, site reliability, cloud, platform, infrastructure, security, cyber, qa, test, sdet, automation, embedded, firmware, blockchain, research scientist, applied scientist, llm, nlp, computer vision`.
  - Non-tech `engineer` titles are excluded: `sales engineer, solutions engineer, support engineer, customer engineer, field engineer, civil, mechanical, electrical, hvac`, plus `recruiter, account executive, marketing, sales`. A title with "data" also needs one of engineer, scientist, analyst, developer, intern, ml or ai.
- **Seniority, rejected** when the title has any of: `senior, sr, sr., staff, principal, lead, manager, director, head, vp, vice president, chief, architect, distinguished, fellow, expert`, or a level `ii, iii, iv, 2, 3, 4, l4+, level 3+`.
  - Junior markers keep a title even when it also says "lead" in a team name: `intern, internship, graduate, new grad, junior, jr, entry, associate, trainee, fresher, apprentice, early career, campus, i, 1, level 1`.
  - A title with no marker is kept, because "Software Engineer" at an India office is often new-grad eligible. Documented decision: precision over recall is applied to the senior side only.
- **Location kept** when one holds, checked in this order:
  - The location or title names India, an Indian city (with old names: Bombay, Madras, Calcutta, Bangalore...) or an Indian state (word-bounded, so "Indiana" and "Indianapolis" do not match).
  - The location is blank and the board's registry category is `indian`.
  - The posting is remote (flag or text) and the location names an India-including region (APAC, Asia, South Asia, IST, UTC+5:30).
  - Otherwise a remote posting is rejected when it names a restricted region (countries, US states, "Raleigh, NC"-style state codes, US/UK/EU and time-zone codes, but not "(PT)" in a title, which is part-time) or any other concrete place ("Remote; Lisbon"). Worldwide words (worldwide, anywhere, global) are read from the location only and only after this check, so "Remote - Anywhere in the US" is rejected. Bare "Remote" counts as unrestricted: a documented risk, because some US companies mean US-only.
- **Not tech, refined:** role titles (`sales engineer`, `support engineer`, `recruiter`, `security guard`, `ai trainer`...) always fail; business domains (`finance`, `sales`, `marketing`, `legal`...) fail only when the title has no strong role word (`engineer`, `developer`, `sde`, `swe`, `sdet`, `programmer`), so "Software Engineer, Financial Systems" is kept.
- **Seniority, refined:** a decimal number is not a level ("Web 3.0"); "lead"/"leader" give way to a junior marker or the source's entry-level metadata; "manager", "architect" and other soft words give way only to "intern"; bare "I"/"1" are not junior markers.

### Fingerprint (`listings/fingerprint.py`)

A conservative, exact key, `company|title|bucket`:
- **Company:** NFKD with accents stripped, case-folded, punctuation turned into spaces, and trailing legal suffixes dropped (`inc, incorporated, llc, ltd, limited, pvt, private, corp, corporation, co, company, gmbh, plc, sa, bv, ag, technologies pvt` is NOT dropped, only the legal tokens).
- **Title:** the same folding. A parenthetical *location or work-mode* suffix (`(remote)`, `- remote`, `(india)`, `(bengaluru)`) is dropped.
- **Bucket:** `remote`; the canonical Indian city (`bangalore` = `bengaluru`, `gurgaon` = `gurugram`); `in` (India with no city); or the first location segment, normalized.

There is no synonym folding ("SDE I" ≠ "Software Development Engineer 1"): a false merge would hide a real job. An empty company or title gives no fingerprint, so there is no dedupe. Old Listings get a fingerprint when they are next upserted; nothing is backfilled.

### Precedence

ATS sources (3) > `remoteok`/`himalayas`/`jobicy` (2) > `linkedin` (1). `manual` is excluded.
- A draft whose fingerprint matches an active pool Listing of *another* source with precedence ≥ its own is a duplicate: nothing is inserted, the winner's id is in the ingested set, and the winner is NOT touched (only its own Source keeps it seen). The draft's own active, unpinned row (e.g. a LinkedIn row stored before fingerprints, with a NULL fingerprint) is superseded. A pinned own row is upserted as usual, so its `last_seen_at` keeps moving.
- When the new draft has higher precedence, it is upserted, and other-source active, unpinned pool Listings with the same fingerprint and LOWER precedence are expired (superseded).

### Passes and expiry

- `app.source_passes` (`id uuid`, `pass_id uuid`, `source`, `started_at`, `finished_at`, `ok` int, `failed` int, `succeeded` bool NULL, `last_board_id` bigint) is unique on `(pass_id, source)`. `pass_add` counts only board ids above `last_board_id`, so a repeated job (at-least-once delivery) never counts a board twice; an aggregator counts as board 1.
- The scheduled first board job's `pass_id` is `uuid5` of the UTC date, and the aggregator pass is `uuid5` of the 12-hour slot, so a retried job joins its pass. An aggregator read under 11.5 h ago is skipped.
- A board pass is `succeeded` for a Source when `ok ≥ 1` and `failed ≤ ok`. An aggregator run is succeeded when its fetch succeeded. A continuation that finds collection switched off still closes its pass; the aggregator job always closes its pass.
- **Auto-disable:** a failure counts at most once per pass per board (`company_boards.last_failed_pass_id`), and `rate_limited` / `timeout` never count. When the pass closes, a succeeded Source disables its boards at `BOARD_DISABLE_AFTER_FAILURES` (`enabled = false` only where enabled: an admin's disable is never undone); a failed Source (an outage: failed > ok) takes this pass's failures back.
- Expiry joins on the Mth most recent succeeded pass's `started_at` per source:
  - ATS: `BOARD_UNSEEN_DAYS` = 4, `BOARD_UNSEEN_PASSES` = 2, AND the Listing's own board (`company_boards` on `ats = source`, `slug = split_part(source_job_id, ':', 1)`) must have been read completely after that cutoff (`last_ok_at > cutoff`). A failing board, or a page-capped one (SmartRecruiters), never expires its Listings as unseen.
  - Aggregators: the existing `LISTING_UNSEEN_DAYS` / `LISTING_UNSEEN_RUNS` (14/3), because aggregator windows lag.
- Pass rows older than 90 days are deleted by `listings.purge`.

### Schedules and timing

- `listings.collect_boards` runs daily at 00:30 UTC (06:00 IST), so a pass is done before Students' morning.
- `listings.collect_aggregators` runs every 12 h from 00:45 UTC.
- The drain runs every 5 min. A board pass of 639 boards / 40 is about 16 jobs, or about 80 min of drains, each job at most about 90 s on a concurrency-1 worker. Priority jobs still go first, because the drain works the priority queue before default.
- **Wall-clock bounds:** each board read, details included, runs under `asyncio.timeout(40 s)` (a `timeout` failure); details stop 5 s before that. The job starts no chunk after `min(BOARD_JOB_BUDGET_SECONDS, what is left of the drain - 40 s - 15 s)`, so it ends inside the drain even when it starts late. Each chunk commits its board status, pass counts and ingest together, so a cancelled job loses at most one chunk.

### Eviction order

Unchanged and source-agnostic: lowest `relevance`, then oldest `last_seen_at`; pinned Listings are never evicted. The board and aggregator collections keep the pool small: about 1–3k kept Listings against the 30k cap. Their Listings are refreshed daily, so they do not push LinkedIn or manual Listings out unless the pool is near the cap. Then the stalest Listings, by `last_seen_at`, go first, whichever source they are from. Manual Listings are tracked, and therefore pinned.

### Memory

Greenhouse and SmartRecruiters lists are fetched without descriptions, and details are fetched only for kept jobs: at most `BOARD_DETAIL_MAX` (15) per board. Lever and Ashby lists include descriptions. Every body is read into one `bytearray` (capped at 20 MiB) that is emptied right after parsing. A body over 6 MiB (declared, or found while streaming) waits until no other body is in flight and holds the others back until it is parsed (`BodyGate`). The posting list is emptied after filtering, so only kept drafts survive, and they are ingested per chunk.

### Decisions made during implementation

- **Source chips are grouped.** The web shows three Source chips: Company sites (the 5 ATS), Remote job boards (the 3 aggregators) and LinkedIn. They are kept in `src=careers|boards|linkedin`, and the web expands them to the API's repeatable `source` ids.
- **Attribution and links:**
  - ATS: "via Greenhouse · Stripe careers"; Apply reads "Apply on company site".
  - Aggregator: "via Remote OK", shown as a link back to the job on the aggregator.
  - The aggregator's own link (`ListingOut.attribution_url`: Himalayas' job page rebuilt from its id, Remote OK's and Jobicy's `url`) uses only `rel="noopener"`, because their terms require a followed link. Every other outbound link keeps `noopener noreferrer nofollow`, including Himalayas' Apply link, which goes to the company's site and reads "Apply on company site".
- **All Source chips selected sends no filter** (the same as none).
- **Redirects:** only a same-host https redirect is followed (at most 3); anything else is the `redirect` error kind.
- **`httpx` stays in adapters:** an import-linter contract forbids direct `httpx` imports in core, ports, modules and `app.main` (indirect, via the adapters app wiring installs, is allowed).
- **Seed snapshot:** migration 0022 seeds from `api/migrations/data/0022_company_boards.json`, frozen; the live registry JSON keeps growing through the admin script. The downgrade refuses while a Listing of the new sources is pinned or tracked.
- **Admin script:** a SmartRecruiters board must report the same company name as `--name` (slugs are easy to mistype into another company's board).

### Known risks

- **SmartRecruiters page cap.** A board is read up to 10 pages of 100 (1000 postings). A bigger board is marked partial (no `last_ok_at`, so no unseen expiry), but postings past the cap are not collected. Accepted: no registry board is near the cap today.
- **Unknown `source` ids on the feed are a 422,** not ignored. Kept: the web only sends known ids, and a 422 surfaces a stale client rather than silently widening the feed.
- **Web component test:** the web has no React test runner (`node --test` on `.ts` only), so the badge and Apply anchors render from one pure helper, `outboundLinks`, and that helper is what the tests check.
- **Dedupe compares a draft only with other sources.** Cross-source dedupe looks only at active shared-pool Listings of *other* Sources, so a Source's own fixtures and collections behave exactly as before.
- **`listings.ingested` counts `duplicates` only when there are any**, so existing exact-count assertions are unchanged.
- **Remote OK has no usable tag filter** (`?tag=dev` returned the same unfiltered set), so it is one `GET /api` every 12 h. Most of its latest 100 jobs are non-tech or US-only. That is expected, and the filter rejects them.
- **The response cap was raised to 20 MiB.** The dry run found OpenAI's Ashby board at about 15 MB, the only board over 12 MiB.

## Spec Change Log

## Review Triage Log

## Verification

- **API:** full pytest suite (2055 passed, 3 skipped), `lint-imports` (8 contracts kept) and `check_exposed_schema.py` (passed), against a throwaway postgres:17 container.
- **Web:** `gen:api`, `lint`, `typecheck`, `e2e:typecheck`, `npm test` (248 passed) and `build`.
- **Dry run against the real sources:** `scripts/dry_run_sources.py`, 2026-12-14, no database writes.
  - **30 sampled boards:** 803 postings fetched and 19 kept. Rejected: 540 `not_tech`, 162 `too_senior`, 82 `location`. No errors. Each 3-board batch took 2.5 s on average and 11.4 s at most (a Workable board spaced 10 s). 51 s in total. Python heap peak 7.4 MiB.
  - **All 639 boards:** 638 OK. One failure, `ashby/openai` `too_large` at 12 MiB, which led to the 20 MiB cap. 46,702 postings fetched and 454 kept: greenhouse 184, ashby 120, lever 84, smartrecruiters 66, workable 0. 226 details were fetched. The pass took 374 s at concurrency 3, which is about 16 jobs of 40 boards. Heap peak 58.7 MiB.
  - **Biggest boards, after the review fixes (2026-12-14):** `--only` ashby/openai, notion, ramp and greenhouse databricks, stripe, airbnb, anthropic, cloudflare, datadog: 9 OK, 4,639 fetched, 16 kept, 14 details, 17.3 s. Heap peak 74.4 MiB, and 73.9 MiB for `ashby/openai` alone: the peak is that one board's parsed ~15 MB answer (Ashby always includes descriptions), now read alone behind the `BodyGate`, so it no longer adds to other boards in flight. (The 58.7 MiB above did not include OpenAI, which failed at the old 12 MiB cap.)
  - **Aggregators:**

    | Aggregator | Fetched | Kept |
    |---|---|---|
    | remoteok | 100 | 0 |
    | himalayas | 195 | 31 |
    | jobicy | 40 | 7 |
