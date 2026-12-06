---
title: 'UI redesign (clean & modern) and hide Google sign-in'
type: 'feature'
created: '2026-12-06'
status: 'in-review'
baseline_commit: 'fa008ae5dcde6cde34de5243d0669ef63920c850'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/web/AGENTS.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The live web app works but looks unfinished. The home page is a developer scaffold ("API: …", "API health: ok"), and every screen is unstyled text and default inputs. Separately, "Continue with Google" leads to a Supabase error, because the Google provider isn't enabled.

**Approach:**
- Hide Google sign-in behind an env flag that is off by default.
- Give the whole web app one consistent "clean & modern" design system, in the spirit of Linear or Notion, with full dark mode: a marketing landing page, polished auth and onboarding, and an app shell with navigation.
- Restyle every page and component.
- Keep every behaviour, route, API call, text rule and test unchanged.

## Boundaries & Constraints

**Always:**
- **Google sign-in:** render `GoogleButton` and its "or" divider only when `NEXT_PUBLIC_GOOGLE_AUTH_ENABLED === "true"`. It is unset in production, so there is no Google button on `/login` or `/signup`. Pure helper plus a test.
- **Design system:**
  - Tailwind 4 with the existing shadcn tokens in `web/src/app/globals.css`, kept as CSS variables for light and dark.
  - **Brand:** one accent colour, a confident indigo/violet such as `oklch(0.55 0.2 275)`. Neutrals are zinc/slate. The radius is about 10–12px. Shadows are soft and subtle, and borders are 1px hairlines.
  - **Typography:**
    - Geist Sans for text and Geist Mono for mono; keep whatever is already wired, else use `next/font`.
    - A clear scale: page titles text-2xl/3xl semibold with tight tracking, section titles text-lg, body text-sm/base, and muted-foreground for secondary text.
  - Spacing uses a 4px rhythm and generous white space.
  - Dark mode follows the system (`prefers-color-scheme`); a toggle is optional. Every token needs a dark value, and contrast must be at least WCAG AA.
- **Reusable UI primitives** in `web/src/components/ui/`, in shadcn style using the existing `radix-ui`, `class-variance-authority` and `lucide-react` (no new dependencies unless they are shadcn-standard and pinned):
  - `Button` (variants: default, secondary, outline, ghost, destructive, link; sizes sm/md/lg/icon), `Input`, `Textarea`, `Label`, `Select` (native is fine), `Checkbox`;
  - `Card` (Header, Title, Description, Content, Footer), `Badge` (variants incl. success, warning, muted), `Alert` (info, warning, destructive), `Skeleton`, `Separator`, `EmptyState` (icon, title, description, action);
  - `PageHeader` (title, description, actions), `Tabs` if needed, plus the existing `AlertDialog`.
  - Replace ad-hoc class strings across components with these primitives.
- **Landing page** (`/`), for signed-out visitors (a signed-in user still sees it, with "Open my feed"):
  - a top nav with a logo wordmark (a lucide `Rocket` or similar icon plus "CareerLaunch") and Log in / Sign up;
  - a hero: headline "Land your first role, faster.", a subheadline about ranked internships and jobs matched to your skills, primary CTA "Get started — it's free" to `/signup`, and a secondary "Log in";
  - a 3–4 card feature grid: Ranked feed with explained Match Scores; Skill Profile from your Resume; Track every application; Bring your own Apify key for fresh LinkedIn Listings (cost-capped);
  - a "How it works" row of 3 steps, then a footer with the not-affiliated notice and a privacy note.
  - **Remove** the "API:" line and the API health widget from `/`. `health-status.tsx` may stay unused or be deleted, and its tests updated.
- **Auth pages** (`/login`, `/signup`, `/auth/error`, `/account-deleted`):
  - a centred card on a subtle background, with the logo, title, short description, labelled inputs, and a full-width primary button with a loading state;
  - inline field errors; the links between login and signup.
  - The email-confirmation "check your inbox" state is clearly styled.
- **App shell** for signed-in routes (`/feed`, `/listings`, `/tracker`, `/settings/*`, `/onboarding`):
  - **Navigation:**
    - a sticky top bar with the logo, nav links (Feed, Listings, Tracker), and a user menu (email, Settings, Log out using the existing `SignOutButton` behaviour), with the active link highlighted;
    - on mobile, a compact menu (a sheet or dropdown); no horizontal scroll at 360px width.
  - Content lives in a max-width container (about 1100px) with consistent page headers.
- **Feed and Listings:**
  - Listing cards with the title (semibold), company and location with icons, a job-type Badge, posted/deadline dates, and skill chips;
  - the score badge (coloured by band: ≥80 green, ≥60 indigo, else muted), "Why this score", Save / "Saved · Open", the source attribution and the not-affiliated notice in muted text, and an Apply button (external-link icon, only when `url` is set).
  - The grid is 1 column on mobile and 2 on large screens, or a list with good density.
  - Skeleton loading states, `EmptyState` for empty and setup cases, and polished threshold toggle, search bar and filter bar.
  - The breakdown dialog gets nicely styled matched/missing chips and component progress bars (points out of max).
- **Tracker:**
  - the "Upcoming deadlines" card at the top; a filter bar; Application rows or cards with a Status Badge colour per status;
  - the "No longer in the pool" badge; the detail page with clear sections (Status actions as buttons, Details, History as a vertical timeline, Danger zone for delete); a polished `/tracker/new` form.
- **Onboarding and Settings:**
  - **Onboarding:** a step indicator (Consent → Resume → Skills → Preferences → Done).
  - **Settings:** a hub of cards linking to each settings page with an icon and description. Each settings page uses a `PageHeader` and Card sections.
  - Consent, Resumes, Documents, Skills, Preferences, Provider Key (setup steps as a numbered list, usage table styled, caps form) and Account (Danger zone) are all polished.
- **States:** every loading state uses Skeletons or spinners, every empty state uses `EmptyState`, every error uses `Alert` with a retry button, and the existing texts are kept.
- **Accessibility:**
  - visible focus rings; labels on all inputs; `aria-live` regions kept; colour never the only signal (badges carry text);
  - buttons have an accessible name.
- **Preserve behaviour exactly:**
  - no changes to API calls, routes, redirects, `safeNextPath`, auth flows, the draft handling, the login-again links, data handling, or any helper in `web/src/lib` (except adding the Google flag helper);
  - all existing node tests keep passing; existing user-visible strings that tests assert stay identical;
  - plain text rendering of scraped and user text; external links stay `rel="noopener noreferrer"` and go through `safeExternalUrl`.
- **Visual check:** run `npm run build` and `next start`, then capture screenshots of `/`, `/login`, `/signup` and `/auth/error` at desktop (1280px) and mobile (390px), light and dark. Save them under the scratchpad (not the repo) and list them in Implementation Notes. Signed-in pages are checked by build, typecheck and code review.

**Never:**
- Change the API, the generated client or business logic.
- Add analytics or tracking.
- Add remote images or fonts from non-allowlisted CDNs (`next/font` is fine).
- Use `dangerouslySetInnerHTML`.
- Break the CSP headers from `next.config.ts`; don't add inline scripts beyond Next's own.
- Show the Google button when the flag is unset.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|---|---|---|---|
| Google flag unset | production | no Google button or "or" divider on `/login` and `/signup` | N/A |
| Google flag "true" | dev | the button shows as before | N/A |
| Landing | signed out | hero, features, how-it-works, footer; no API health text | N/A |
| Mobile | 360–390px | no horizontal scroll; nav collapses | N/A |
| Dark mode | OS dark | every page readable, tokens switch | N/A |
| Feed empty, setup, provisional | the existing states | `EmptyState` or `Alert` with the existing texts and links | N/A |
| Listing without URL | manual job | no Apply button | N/A |
| Errors | API 401/404/500 | the existing behaviour, styled `Alert` with retry; LogInAgainLink unchanged | N/A |
| Tests | node tests | all pass unchanged (plus the new flag test) | N/A |

</frozen-after-approval>

## Code Map

- `web/src/app/**/page.tsx` -- every route; `web/src/app/layout.tsx` -- root layout, fonts, body classes; add an app-shell layout component used by signed-in pages (not a route-group move that changes URLs).
- `web/src/app/globals.css` -- tokens (light and dark), brand colour.
- `web/src/components/ui/{button,alert-dialog}.tsx` -- existing shadcn primitives; add the rest here.
- `web/src/components/auth/{auth-form,google-button,sign-out-button,log-in-again-link}.tsx`, `web/src/components/{feed,listings,matching,tracker,consent,resumes,documents,skills,preferences,provider-key,account}/*` -- restyle; keep logic.
- `web/src/lib/*` -- helpers and texts (do not change behaviour); add the Google flag helper and its test.
- `web/next.config.ts` -- CSP headers (keep compatible).

## Tasks & Acceptance

**Execution:**
- [x] Google flag and test; tokens and brand; UI primitives.
- [x] Landing, auth and app shell.
- [x] Feed, listings, breakdown, tracker, onboarding, settings restyled.
- [x] Lint, typecheck, tests, build; screenshots of the public pages.

**Acceptance Criteria:**
- Given production (flag unset), when a visitor opens `/signup`, then there is no Google button, and email sign-up works as before.
- Given the redesigned app, when lint, typecheck, `npm test` and `npm run build` run, then all pass, and every route renders with the shared design system in light and dark.

## Implementation Notes

- Google flag: `web/src/lib/google-auth.ts` (`isGoogleAuthEnabled`, `GOOGLE_AUTH_ENABLED`) + test; documented in `.env.example`.
- Dark mode follows `prefers-color-scheme` (the `dark:` variant is a media query); brand `oklch(0.55 0.2 275)` (dark: `oklch(0.72 0.15 275)` with dark text for AA).
- App shell: `web/src/components/app-shell/app-shell.tsx`, mounted by `layout.tsx` in `/feed`, `/listings`, `/tracker`, `/settings`, `/onboarding` (no URL changes). `usePathname` is read inside `<Suspense>`.
- `health-status.tsx` deleted (no tests referenced it). `me-card.tsx` was already unused; left as is.
- New small behaviour: "Try again" buttons on load errors (re-run the existing fetch).
- Verification: lint, typecheck, `npm test` (136 pass), `npm run build` clean. Screenshots (Playwright + system Chrome), horizontal overflow 0 and no Google button on every page:
  - C:/Users/gupta/AppData/Local/Temp/claude/980401288992ce2b/412350ce-beb2-4a46-8c52-d8fcd5bb312d/scratchpad/ui-shots/{home,login,signup,auth-error,account-deleted}-{desktop,mobile}-{light,dark}.png
  - C:/Users/gupta/AppData/Local/Temp/claude/980401288992ce2b/412350ce-beb2-4a46-8c52-d8fcd5bb312d/scratchpad/ui-shots/{home,login,signup,auth-error,account-deleted}-mobile360-light.png

## Spec Change Log

## Review Triage Log

## Verification

**Commands:**
- `cd web && npm run lint && npm run typecheck && npm test && npm run build` -- expected: clean (delete `web/.next` first if the build fails with EPERM)
