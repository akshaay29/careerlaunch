---
title: 'Pre-launch review fixes'
type: 'bugfix'
created: '2026-11-27'
status: 'in-review'
baseline_commit: 'ea3d106bb203f5ee5ac30c60fa6eb6485cd0e644'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/docs/go-live.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-Careerlaunch-2026-11-07/ARCHITECTURE-SPINE.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A pre-launch review found problems, all checked against the code, that would stop the first release, let an unauthenticated client exhaust the API's memory, or let a misconfigured production deploy look healthy while failing. It also found smaller hardening and documentation gaps. All of these must be fixed before the owner enters production secrets.

**Approach:** Small, targeted fixes across the API, the release workflow, the web app and the go-live docs. Each fix has a test where code changes. No product behaviour changes.

## Boundaries & Constraints

**Always** (each item is required):

1. **Release workflow.** `.github/workflows/migrate-deploy.yml`, migrate job: add `SUPABASE_URL: ${{ secrets.SUPABASE_URL }}` to the job-level `env`. Today `ENVIRONMENT: prod` makes `get_settings()` (Alembic `env.py`, `check_exposed_schema.py`) raise without it, so the release fails at step 1.
   - Also set `persist-credentials: false` on every `actions/checkout` step in all workflows.
2. **Global request body cap (HIGH).** `BodySizeLimitMiddleware` (`api/app/core/limits.py`, wired in `api/app/main.py`) applies a default cap, `MAX_REQUEST_BODY_BYTES` = 64 KiB, to every request that has a body. The cap is enforced from `Content-Length` and while streaming, before any parsing or auth.
   - The existing larger per-route limits for `POST /resumes` and `POST /documents` stay.
   - Over-limit requests get the existing 413 problem+json.
   - Tests:
     - an unauthenticated 1 MB JSON body to `PUT /api/v1/preferences` gets 413, not 401/422, and is not parsed;
     - a chunked body without `Content-Length` over the cap gets 413;
     - normal requests and uploads still work.
3. **Prod startup checks (fail fast).** A function run at API startup when `ENVIRONMENT=prod`, in the app factory or lifespan. It is not a `Settings` validator, so migrations and scripts that run with `ENVIRONMENT=prod` but without the API's runtime secrets are unaffected. It refuses to start with one clear message listing every problem found:
   - `DATABASE_URL` is loopback, or uses port 6543 (the transaction pooler);
   - `WEB_ORIGIN` is not `https://`;
   - `SUPABASE_URL` is not `https://`;
   - any of `DRAIN_SECRET`, `SUPABASE_SERVICE_ROLE_KEY` or `CREDENTIALS_MASTER_KEYS` is missing.

   Also, in `Settings`:
   - strip surrounding whitespace from every secret value;
   - require `SUPABASE_URL` to be https when `ENVIRONMENT=prod`;
   - make a `ValidationError` while loading settings print `errors(include_input=False)` style messages, never field values. Today a failing validator echoes the tail of raw secrets.

   Tests cover each rule, and a test confirms a secret value never appears in the startup error text.
4. **Prod API surface.** When `ENVIRONMENT=prod`, `docs_url`, `redoc_url` and `openapi_url` are None. `app.openapi()` keeps working for `scripts/export_openapi.py`.
   - `create_async_engine(..., hide_parameters=True)`.
   - The uvicorn access log never contains query strings: a logging filter replaces the query part of the request line with `?…`.
   - `render.yaml` no longer lists `http://localhost:3000` in prod CORS.
   - Tests for each.
5. **Connection budget for Supabase free tier.**
   - `DB_POOL_SIZE` (default 3) and `DB_MAX_OVERFLOW` (default 2) feed the SQLAlchemy engine.
   - `JOBS_POOL_MAX_SIZE` (default 2) feeds the Procrastinate connector.
   - Add them to `.env.example` and `render.yaml`. Document the total per instance in `docs/go-live.md`.
6. **Apify dataset download cap (MEDIUM).** `ApifyProviderRunner.fetch_items` and the other JSON responses in `api/app/adapters/apify/runner.py` stream the response with a byte cap of 10 MB, configurable as `APIFY_MAX_RESPONSE_BYTES`. A larger response raises `ProviderUnavailable` (logged by type only). The poll then fails the run as `oversized` and does not retry it as transient. Tests use `httpx.MockTransport`.
7. **Breakdown view event idempotent.** `POST /listings/{id}/match/viewed` records at most one `matching.breakdown_opened` event per (owner, listing, UTC day). Repeats return 204 and write nothing. Test it.
8. **Script safety.**
   - `scripts/seed_demo_listings.py` refuses (exit 2) when the database host is not loopback, whatever `ENVIRONMENT` says.
   - `scripts/block_listing.py` requires `--yes-prod` whenever the database host is not loopback, not only when `ENVIRONMENT=prod`.

   Tests for both.
9. **go_live_check.** The drain-HTTP check accepts any 2xx (the drain returns 202). Fix the test that inserted 200.
10. **Web security headers.** `web/next.config.ts`:
    - set `poweredByHeader: false`;
    - add `headers()` for all routes:
      - `Content-Security-Policy: frame-ancestors 'none'; base-uri 'self'; object-src 'none'; form-action 'self'`;
      - `X-Content-Type-Options: nosniff`;
      - `Referrer-Policy: strict-origin-when-cross-origin`;
      - `X-Frame-Options: DENY`;
      - `Permissions-Policy: camera=(), microphone=(), geolocation=()`.

    Don't add a `script-src`; it would break Next's inline runtime. A test (or build check) asserts the headers config.
11. **Web build env guard.** When `VERCEL_ENV === "production"`, the build fails with a clear error if `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_SUPABASE_URL` or `NEXT_PUBLIC_SUPABASE_ANON_KEY` is unset. Local builds and CI keep working unchanged.
12. **Web auth hardening:**
    - `safeNextPath` (`web/src/lib/auth-paths.ts`) parses once, returns `pathname + search + hash`, and rejects any value whose normalised pathname starts with `//`. Add tests for `/.//evil.com`, `/..//evil.com`, `/%2e//evil.com` and `/a/..//evil.com`.
    - `/auth/confirm` accepts only `email` and `signup` OTP types.
    - Sign-out and account deletion clear the add-external-job draft (`DRAFT_STORAGE_KEY`) and use a hard navigation (`window.location.replace`) to `/login` or `/account-deleted`.
    - "Session ended → Log in again" links sign out locally (`supabase.auth.signOut({ scope: "local" })`), then go to `/login?next=<current path>`.
13. **Go-live docs** (`docs/go-live.md`, and the MANUAL text in `go_live_check.py`). Add:
    - **Email:** custom SMTP must be configured in Supabase Auth, because the built-in sender only reaches project members. Raise the email rate limit.
    - **Supabase Auth URLs:** set the Site URL and Redirect URLs (`https://<web>/**`), and paste the confirmation template.
    - **Vault:** create the Vault secrets in the Vault UI, not the SQL editor.
    - **Commands:** the seed command must include `DATABASE_URL="$MIGRATION_DATABASE_URL"`.
    - **Database URLs:** use `?sslmode=require` on both.
    - **Service-role key:** use the legacy `service_role` JWT key, not an `sb_secret_` key.
    - **Backups:**
      - `pg_dump` major version must be at least the server's.
      - Storage files are not in the dump; export them or accept the loss.
      - A restore needs `CREATE EXTENSION pg_trgm` and 0003's pg_cron SQL re-run.
    - **Platforms:**
      - Free Supabase projects pause after 7 days of inactivity.
      - Vercel must support the Node version in `web/package.json` `engines`.
      - Add branch/tag protection rules on the GitHub `production` environment.
    - **Secrets checklist:** the ordered list of what to set where:
      - Supabase;
      - Render API;
      - Vercel;
      - GitHub `production`;
      - operator shell.

**Never:**
- Change product behaviour, scoring, search or job semantics beyond the items above.
- Add `script-src` CSP.
- Make the migrate job need API-only secrets.
- Real secrets anywhere.
- Weaken existing tests.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|---|---|---|---|
| Release migrate | `ENVIRONMENT=prod`, `SUPABASE_URL` set, no `DRAIN_SECRET` | Alembic and the exposed-schema check run | N/A |
| Big body, no token | 1 MB JSON to `PUT /preferences` | 413 problem+json, body not parsed | N/A |
| Chunked big body | no `Content-Length`, 100 KB streamed | 413 | N/A |
| Upload | 4 MB résumé to `POST /resumes` | accepted as before | N/A |
| Prod start, bad config | `ENVIRONMENT=prod`, `DATABASE_URL` on 127.0.0.1, `WEB_ORIGIN` http, no `DRAIN_SECRET` | refuses to start; one message lists all three; no secret values in it | N/A |
| Prod start, good config | all set, https | starts; `/docs` and `/openapi.json` 404 | N/A |
| Settings error | malformed `CREDENTIALS_MASTER_KEYS` with other secrets set | error text has no secret values | N/A |
| Access log | `GET /listings/search?q=secret+term` | log line shows the path without the query | N/A |
| Apify oversize | dataset response over 10 MB | run failed as `oversized`; no crash; no retry storm | N/A |
| Breakdown viewed | 5 POSTs for the same Listing in one day | one event | N/A |
| Demo seed to prod | `DATABASE_URL` host not loopback | exit 2, nothing written | N/A |
| Drain check | `net._http_response` holds a 202 in the window | PASS | N/A |
| Web headers | any page | CSP frame-ancestors, nosniff, Referrer-Policy, X-Frame-Options; no X-Powered-By | N/A |
| Web prod build | `VERCEL_ENV=production`, API URL unset | build fails with a clear message | N/A |
| Next path | `/login?next=/.//evil.com` | falls back to the default page | N/A |
| Confirm link | `type=magiclink` | rejected (error page) | N/A |

</frozen-after-approval>

## Code Map

- `.github/workflows/migrate-deploy.yml` (migrate job ~lines 24-72), `ci.yml`, `health-drain.yml`.
- `api/app/core/limits.py` (`BodySizeLimitMiddleware`, `BodyLimits`), `api/app/main.py` (middleware wiring ~line 188, FastAPI constructor ~line 179, health route), `api/app/core/config.py` (Settings, `_blank_is_none`, `_prod_needs_real_supabase`, `get_settings`), `api/app/core/db.py` (`create_async_engine` ~line 51), `api/app/core/jobs.py` (`PsycopgConnector` ~line 71), `api/app/core/logging.py` (`configure_logging`, uvicorn.access handling ~line 90), `api/app/adapters/apify/runner.py` (`_send`, `_run_call`, `fetch_items`), `api/app/modules/listings/service.py` (`poll_provider_run` fetch error handling), `api/app/modules/matching/service.py` / `repo.py` (breakdown viewed), `api/scripts/{seed_demo_listings.py,block_listing.py,go_live_check.py}`, `render.yaml`, `.env.example`.
- `web/next.config.ts`, `web/src/lib/auth-paths.ts` (+ test), `web/src/app/auth/confirm/route.ts`, `web/src/components/auth/sign-out-button.tsx`, `web/src/components/account/delete-account.tsx`, `web/src/lib/manual-listing.ts` (`DRAFT_STORAGE_KEY`), the "Log in again" links (feed-view, tracker-view, application-view, listing views, settings views).
- Tests: extend existing files (`test_limits*.py` or new `test_body_limits.py`, `test_settings.py`, `test_prod_startup.py`, `test_apify_adapter.py`, `test_breakdown_event.py`, `test_go_live_check.py`, script tests, `auth-paths.test.ts`). Postgres at 127.0.0.1 with `timezone=UTC`; also check new tests via `localhost`. On Windows, run uvicorn only through the README's selector-loop instructions. Low-entropy fake values only.

## Tasks & Acceptance

**Execution:**
- [x] API items 2–9 with tests.
- [x] Workflow and `render.yaml` items 1, 4 and 5.
- [x] Web items 10–12 with tests.
- [x] Docs item 13.

**Acceptance Criteria:**
- Given the release workflow's migrate job env, when Settings load, then no error is raised (asserted by a test that builds Settings from exactly that env).
- Given the full API suite, import-linter, the exposed-schema check, and the web lint, typecheck, test and build, when they run, then everything passes.

## Implementation Notes

- **1 Release workflow.** `SUPABASE_URL` moved to the migrate job's `env` (and its secret check); every `actions/checkout` has `persist-credentials: false`. `test_prod_startup.py` builds Settings from exactly the migrate job's env and checks every checkout.
- **2 Body cap.** `BodySizeLimitMiddleware` now applies `MAX_REQUEST_BODY_BYTES` (64 KiB) to every request, per-route limits for `/resumes` and `/documents` kept. `test_body_limits.py`.
- **3 Prod startup.** `config.check_prod_config()` runs in the lifespan (not a Settings validator); `ProdConfigError` lists every problem by key. Settings: secrets stripped (`database_url` too), https `SUPABASE_URL` in prod, `hide_input_in_errors=True` (errors never echo input). Loopback/port parsing in `database_endpoints()` handles host lists, IPv6, `host`/`port` query params and Unix sockets.
- **4 Prod surface.** Docs/redoc/openapi URLs are None in prod (`app.openapi()` still works); `hide_parameters=True`; `AccessLogQueryFilter` on `uvicorn.access`; CORS_EXTRA_ORIGINS removed from `render.yaml` and, when unset, means none in prod.
- **5 Connection budget.** `DB_POOL_SIZE`/`DB_MAX_OVERFLOW` feed only the process engine (`get_engine`; NullPool engines unaffected), `JOBS_POOL_MAX_SIZE` the Procrastinate connector. Documented as 8 per instance: the drain also holds one advisory-lock connection outside both pools.
- **6 Apify cap.** `_send` streams and caps every response (Content-Length, then decoded bytes); new port error `ProviderResponseTooLarge(ProviderUnavailable)`. The poll fails the run as `oversized` (get_run oversize also aborts the run). Web shows "Failed: Apify returned too much data".
- **7 Breakdown event.** `core.ops.record_event_once` (advisory xact lock + existence check). The event keeps no Listing id: `entity_type='breakdown_view'`, `entity_id` = UUIDv5(owner, listing, UTC day). The old test asserting two events for two opens was changed to the spec's one-per-day rule.
- **8 Scripts.** `is_loopback_database_url()` guards `seed_demo_listings.py` (exit 2) and `block_listing.py` (`--yes-prod`).
- **9 go_live_check.** Any 2xx passes; test now inserts 202. MANUAL text covers item 13.
- **10–12 Web.** Headers and env guard live in `src/lib/next-config.ts` (tested, also via the real `next.config.ts`, which is now a phase function: the env check runs only in the production build phase). `safeNextPath` parses once; `/auth/confirm` takes only `email`/`signup`; sign-out and deletion clear the draft and use `window.location.replace`; a shared `LogInAgainLink` replaces all 15 "Log in again" links.
- **13 Docs.** `docs/go-live.md` section 0 (ordered secrets checklist, platform limits, connection budget), backup/restore notes, seed command; README and `.env.example` aligned.
- OpenAPI schema unchanged (export diffed against `web/openapi.json`).

## Spec Change Log

## Review Triage Log

## Verification

**Commands:**
- `cd api && uv run pytest -q` -- expected: all pass
- `cd api && uv run lint-imports && uv run python scripts/check_exposed_schema.py` -- expected: clean
- `cd web && npm run lint && npm run typecheck && npm test && npm run build` -- expected: clean
