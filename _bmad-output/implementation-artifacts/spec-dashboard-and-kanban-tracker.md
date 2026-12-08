---
title: 'Release 3: a dashboard home and a kanban Tracker'
type: 'feature'
created: '2026-12-08'
status: 'in-progress'
baseline_commit: 'acbaf7f'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-4-1-save-a-listing-and-track-its-status.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-4-2-my-tracker-view.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-3-3-my-ranked-feed.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-refresh-now-and-remote-search.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:**
- After logging in, a Student lands on onboarding (or the feed) with no overview: what to finish setting up, their best matches, whether a collection ran, where their applications stand and what is due soon are spread over four pages.
- The Tracker is a filtered list. Moving an Application means opening it and pressing a Status button; there is no at-a-glance board of the pipeline.

**Approach:**
- **A. Dashboard** at `/dashboard`: the signed-in home. A responsive grid of independent cards (setup checklist, top matches, Refresh now, Tracker summary, upcoming deadlines), each with its own skeleton and error state.
- **B. Kanban Tracker:** `/tracker` gets a List | Board toggle. The board has one column per Status; cards move by drag and drop (`@dnd-kit/core`) or by a keyboard-friendly "Move to…" menu, always following the existing transition rules (`allowed_next`).

## Boundaries & Constraints

**Always:**
- **Landing and redirects:**
  - A signed-in Student lands on `/dashboard` after login (password, Google, email confirmation) unless a safe `?next=` says otherwise; the fallback of `safeNextPath` becomes `/dashboard`.
  - A signed-in visit to `/` or to a guest-only page (`/login`, `/signup`) goes to `/dashboard` (proxy). The landing page stays for signed-out visitors.
  - Onboarding is kept for Students who have not finished it: `/dashboard` sends a Student whose Preferences were never saved (`GET /preferences` → `saved: false`) to `/onboarding`.
  - Finishing onboarding (the last step, Apify: Continue or Skip for now) goes to `/dashboard`.
  - `/dashboard` is protected (signed-out → `/login?next=/dashboard`).
  - "Dashboard" is the first item of the main nav; the logo links to `/dashboard`.
- **Dashboard cards** (each loads on its own; one failing never breaks the others):
  1. **Greeting + setup checklist**, shown only while a required item is incomplete: Skill Profile, Preferences, consent (required) and Apify connection (optional, labelled). Each item shows done / not done and links to its settings page; a progress bar counts the required items.
  2. **Top matches:** the first 5 feed Listings (`getFeed`, default sort, `limit=5`) with the score badge, Save (with saved state) and an "Open feed" link. Empty states: setup needed, everything below the threshold (explains the threshold and links to the feed), nothing to rank.
  3. **Refresh:** the existing Refresh now button and status line (`RefreshButton`), plus last run time, its result and the next allowed time. A successful refresh reloads Top matches.
  4. **Tracker summary:** a count per Status (each links to `/tracker?view=board&column=<status>`) and "Applied this week".
  5. **Upcoming deadlines:** the next 5 from `listUpcomingDeadlines` (30 days) with relative dates ("today", "tomorrow", "in 4 days"); an empty state.
- **`GET /api/v1/applications/summary`** (`getApplicationSummary`), owner-scoped like every Tracker read: `counts` (every Status, in lifecycle order, zeros included), `total`, and `applied_last_7_days` (Applications whose applied date is within today − 6 … today in the Student's time zone, whatever their Status now). Declared before `/applications/{application_id}`.
- **Board:**
  - `?view=board|list`. With no `view` in the URL the last choice (localStorage) is used, else **list** (existing users are not surprised). Choosing a view writes both.
  - Columns in lifecycle order: Saved, Applied, Interview, Offer, Rejected, Withdrawn; the header shows the name and count. Cards show title, company, deadline and the Status badge; the title opens the Application.
  - Drag and drop with `@dnd-kit/core` (mouse, touch, keyboard sensors). While dragging, columns not in the card's `allowed_next` look disabled and refuse the drop; the card's own column accepts it as a no-op. Dropping on an allowed column calls `transitionApplication`.
  - Optimistic move; on failure the card goes back with an error toast (409 names what is allowed); on success the toast "Moved to <Status>" and the board (and the deadlines card) reload, as the Application page reloads after a change.
  - Moving to Offer asks for confirmation first (Offer is final), as on the Application page.
  - **Keyboard:** every card has a "Move to…" menu (Radix DropdownMenu) listing only `allowed_next`; the drag handle also works with the dnd-kit keyboard sensor (Space to pick up, ←/→ between columns the card may go to, Space to drop, Escape to cancel) with custom screen-reader announcements using Status names. Focus returns to the moved card after a move.
  - **Mobile:** columns scroll horizontally with snap; the touch sensor waits 250 ms (tolerance 8 px) so scrolling never starts a drag.
  - `prefers-reduced-motion`: no drop animation and no transform transitions.
  - The filter bar applies to the board too (company and dates); the Status checkboxes are hidden on the board (every column is shown).
- Pure helpers in `web/src/lib` (`dashboard.ts`, `board.ts`) with `node --test` tests; API tests for the new endpoint, including isolation.

**Never:**
- New transition rules in the web app: the board only offers what `allowed_next` says, and the API stays the authority.
- Reordering within a column, a new table or column, or changes to scoring or collection.
- Blocking the whole dashboard on one card's request.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|---|---|---|---|
| Login | password login, no `next` | `/dashboard` | N/A |
| Not onboarded | Preferences never saved, opens `/dashboard` | replaced by `/onboarding` | Preferences read fails: the dashboard shows (no redirect) |
| Signed-in on `/` | session cookie | 307 to `/dashboard` | N/A |
| Summary | 2 Saved, 1 Applied today, 1 Interview applied 10 days ago | counts saved 2, applied 1, interview 1, others 0; `total` 4; `applied_last_7_days` 1 | N/A |
| Summary isolation | B asks | B's zeros, nothing of A's | N/A |
| Drop allowed | Saved card on Applied | optimistic move, POST, toast "Moved to Applied", board reloads | 409: card returns, toast names the allowed Statuses |
| Drop refused | Saved card over Interview | column disabled, drop ignored | N/A |
| Offer | Interview card on Offer | confirmation dialog first | Cancel: nothing moves |
| Keyboard | Move to… → Withdrawn | same as a drop; focus on the card in its new column | N/A |
| One card fails | feed 500 | Top matches shows its error with Try again; other cards unaffected | N/A |

</frozen-after-approval>

## Code Map

- `api/app/modules/tracker/{repo,service,schemas,router}.py`: `count_by_status`, `count_applied_between`, `summary`, `ApplicationSummary`, `GET /applications/summary`. Tests: `api/tests/test_tracker_summary.py` (new); the isolation enumeration picks the route up automatically (`LIST_ROUTES`).
- `web/src/lib/auth-paths.ts` (`DASHBOARD_PATH`, fallback), `web/src/proxy.ts`, `web/src/components/app-shell/app-shell.tsx` (nav), `web/src/components/landing/landing-actions.tsx`, `web/src/components/consent/onboarding-consent-step.tsx` (finish → dashboard).
- `web/src/lib/dashboard.ts` (+ test): checklist, greeting, relative due text, summary links, refresh summary lines.
- `web/src/lib/board.ts` (+ test): view param and storage, columns and grouping, drop check, keyboard column stepping, announcements, board query, optimistic move.
- `web/src/app/dashboard/{layout,page}.tsx`, `web/src/components/dashboard/*`.
- `web/src/components/tracker/{tracker-view,tracker-board}.tsx`, `web/src/app/tracker/page.tsx`.
- `web/src/components/feed/refresh-button.tsx` (`onStatus` prop).

## Tasks & Acceptance

**Execution:**
- [x] Spec.
- [x] API summary endpoint with tests; regenerate the client.
- [x] Landing/redirects/nav to the dashboard; tests updated.
- [x] Dashboard page and cards; helpers + tests.
- [x] Board view, toggle, DnD, Move to… menu; helpers + tests.

**Acceptance Criteria:**
- Given a Student who finished onboarding, when they log in, then they land on `/dashboard` and see the five cards (the checklist only while something required is missing).
- Given a Student who never saved Preferences, when they open `/dashboard`, then they are sent to `/onboarding`.
- Given the board, when a Saved card is dragged, then only Applied and Withdrawn (and its own column) accept it, and dropping it on Applied moves it with a "Moved to Applied" toast.
- Given a keyboard user, when they open "Move to…" on a card and pick a Status, then the card moves and keeps focus.
- Given the tracker/isolation/auth/health API tests, lint-imports, the schema check, and the web lint, typecheck, test and build, when they run, then all pass.

## Implementation Notes

- **Onboarding finished = Preferences saved.** There is no onboarding flag on the server; Preferences are the last required step (no skip), and `PreferencesOut.saved` already says whether they were ever saved. The dashboard checks it once; a failed read does not redirect (better to show the dashboard than to loop).
- **Checklist rules** (`lib/dashboard.ts` `setupChecklist`):
  - Skill Profile: done when it has at least one skill (vocabulary or custom), whatever its status: hand-typed skills without a readable Resume leave the status `none` or `unreadable`.
  - Preferences: done when `saved`.
  - Consent: done when `provider_runs` is `granted` (what collection and Refresh now need; pool contribution stays a free choice and is not nagged about).
  - Apify connection (optional): done when a key is stored and does not need re-entry.
  - The card is hidden once the three required items are done; the optional item never keeps it on screen. Progress counts required items only. A source that fails to load shows its item as "Couldn't check" (not done, no progress) and a Try again.
  - `checklistDisplay`: the card shows only while a required item is known to be to do. When every required item left is "Couldn't check" (e.g. the Preferences read failed for a set-up Student), only a small "Couldn't check your setup right now." line with Try again shows, so a read failure never presents a finished Student with a setup checklist.
  - Try again re-reads every source, and Preferences too when the dashboard's own read of them failed. A re-read that finds Preferences never saved shows the item as to do; it does not redirect to onboarding (only the dashboard's first read does).
- **Signed-in redirects** (`signedInRedirect` in `lib/auth-paths.ts`, used by the proxy): `/` goes to `/dashboard`; `/login` and `/signup` go to their `safeNextPath(next)` (so a signed-in user following a "log in to continue" link lands where it pointed), falling back to `/dashboard` when `next` is unsafe, missing or itself `/`, `/login` or `/signup` (no redirect loop).
- **Top matches:** when every Listing is below the threshold (`hidden_below_threshold`), the empty card's Open feed goes to `/feed?below=1` so they show at once; a provisional feed shows the feed's provisional notice (`PROVISIONAL_MESSAGE` via `feedNotice`) above the list.
- **Onboarding finish:** the Apify step's Continue / Skip for now navigates to `/dashboard` with the "You're set up" success toast; the separate "done" screen is removed (its links live on the dashboard).
- **Board loading:** pages of 50 (`MAX_PAGE`) following `next_cursor`, at most 10 pages (500 Applications); beyond that a note points to the list view. The Status filter is not sent on the board. Board links (`trackerViewHref(…, "board")`, `filtersForView`) drop any `status` params, so switching list → board removes them from the URL; when a Status filter was dropped that way (or a board URL still carries one), a short note says Status filters don't apply to the board. An empty board's message ignores the Status filter (`boardEmptyMessage`): "No Applications yet" unless the company or date filters are set.
- **Drop rules:** `canDrop(item, to)` is `to !== item.status && item.allowed_next.includes(to)`. During a drag a column is a disabled droppable unless it is allowed or the card's own column. The optimistic copy gets `allowed_next: []` until the server answers (so a second move cannot be based on a guess).
- **Moves in flight and reloads** (pure helpers in `lib/board.ts`, tested):
  - The board keeps the cards with a move in flight and their optimistic Status (`pending`). Every reload re-applies them on top of what it fetched (`withPendingMoves`, `allowed_next: []`), so a reload landing mid-move never snaps a card back. A move's answer bumps the reload version, so a reload started before it is dropped.
  - Success: the card is replaced by the POST response (`replaceItem`); no immediate reload. Once the last move in flight settles, one reload runs (`refreshDelay`): 1.5 s after successes (`REFRESH_DEBOUNCE_MS`, so a burst of moves reloads once), at once if any of them failed or was refused.
  - 409: the card goes back to its previous Status with `allowed_next: []` (shown as "Checking…") until the reload lands (`applyConflict`); the API's 409 body carries only `allowed`, not the current Status, so the server's `allowed` is only used if a body ever names `current`. The toast names the allowed Statuses. 404: undone, "no longer exists" toast, reload.
  - Network error or 5xx (`moveOutcome` → `unknown`, the move may or may not have happened): undone locally and reloaded at once.
  - A failed reload keeps what is shown and shows a warning banner ("Could not update your board. What you see may be out of date.") with Try again, instead of silently keeping stale data. (The app's toast has no action slot, so the Retry is an inline banner.)
  - Cards waiting on the server show "Moving…" / "Checking…" in place of their Move to menu.
- **Focus after a move:** a focus request (id + counter) is made when a move starts and when it settles; a layout effect keyed on it focuses the card's grip only if focus is still on the page body, on what asked for the move (grip, menu item, dialog button) or inside the board, and no menu or dialog is open. Otherwise the request is dropped, so a slow answer never pulls focus away from where the Student went.
- **Offer from the menu:** the Move to menu is non-modal (`modal={false}`) and the Offer confirmation opens on the next tick, after the menu has closed, so the dialog never captures the menu's body pointer-events lock; closing the dialog also clears a leftover `pointer-events: none` on the body when no menu or dialog is open.
- **Final cards:** a card with no move offered and none in flight (`allowed_next` empty) renders a plain grip (`aria-hidden`, not a button, so it is not a tab stop announced as "Move …") and a small "Final" label in place of Move to…; its title link is described by a screen-reader line ("Offer is final, this Application's Status can't change any more."). Focus that would go to a card's grip goes to its title link when it has none.
- **Keyboard sensor:** a custom coordinate getter moves the dragged card to the centre of the previous / next *enabled* column (←/→; ↑/↓ do nothing), so a keyboard drag can only ever land on an allowed column. Announcements (`boardAnnouncements`) name the card and Status ("Picked up Backend Intern, in Saved. It can move to Applied or Withdrawn…").
- **Click vs drag:** the mouse sensor needs 5 px of movement; a click that ends a drag is swallowed so dropping never also opens the Application. The "Move to…" trigger stops mousedown/touchstart so it never starts a drag. The menu is portaled but React still bubbles its events to the card, so the card ignores clicks whose target is outside it, and the menu content stops click, mousedown and touchstart (not pointerdown: Radix's dismissable layer tracks inside presses with a document pointerdown listener, and stopping it would make the next outside click be ignored).
- **Count links:** `/tracker?view=board&column=<status>`; the board scrolls that column into view and focuses its heading.
- **Refresh card:** `RefreshButton` gained an optional `onStatus` callback (every status it applies, or null when its reads stop); the card renders "Last run" (`2 h ago (scheduled)` / `Never`), "Result" and "Next" from it (`refreshLines`). The dashboard wraps its cards in `FeedRefreshProvider`, so a successful refresh reloads Top matches.
- **Card loading:** `useCardLoad` (one fetch per mount / token, only the newest answer kept, Try again). The checklist reads Skill Profile, consents and the key in parallel; one failing marks only its item "Couldn't check"; it renders nothing on a 401 (the other cards show the signed-out line).
- **Per-card error boundary:** each dashboard card is wrapped in `CardErrorBoundary` (a small class component in `dashboard-card.tsx`); a render exception in one card shows that card's "Could not load … (display error)" problem with Try again, which remounts the card (fetching again). The rest of the page stays.
- **Collision detection:** pointer drags use `pointerWithin` only (a pointer over a refused column never falls through to a neighbouring allowed one); keyboard drags use `rectIntersection`. Droppables are re-measured while dragging (`MeasuringStrategy.Always`) because the columns scroll.
- **Dependency:** `@dnd-kit/core` 6.3.1 (exact, like every dependency). `@dnd-kit/sortable` is not needed (no reordering).

## Spec Change Log

## Review Triage Log

## Verification

**Commands:**
- `cd api && uv run pytest -q tests/test_tracker_summary.py tests/test_tracker_list.py tests/test_applications.py tests/test_application_transitions.py tests/test_auth.py tests/test_isolation.py tests/test_health.py` (fresh Postgres 17, UTC)
- `cd api && uv run lint-imports && uv run python scripts/check_exposed_schema.py`
- `cd web && npm run gen:api && npm run lint && npm run typecheck && npm test && npm run build`
