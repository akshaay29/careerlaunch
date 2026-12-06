# Go-live checklist

Work through this before opening CareerLaunch to real Students, and again after any change to
hosting, secrets or schedules. Section 0 is the one-time platform setup. Most of the rest is
checked by a script; the remaining steps are manual, with exact instructions.

## 0. One-time platform setup

### Secrets checklist (in this order)

Each value is set in exactly the places listed. Never put a real value in a file in the repo.
`<web>` is the Vercel production host and `<api>` the Render service host.

1. **Supabase** (dashboard)
   - **Database URLs.** Connect, Session pooler (port **5432**; never the transaction pooler on
     6543 or the IPv6 direct host). Both database URLs below (`DATABASE_URL` for Render and
     `MIGRATION_DATABASE_URL` for GitHub and your shell) are this string with
     `?sslmode=require` appended.
   - **Email (custom SMTP).** Authentication, Emails, SMTP Settings: configure a custom SMTP
     sender (for example Brevo's SMTP relay). The built-in sender only delivers to members of
     the Supabase project's team, so without it real Students never get their confirmation
     email. Then Authentication, Rate Limits: raise the email rate limit (emails per hour) to
     at least the sign-ups you expect in an hour.
   - **Auth URLs.** Authentication, URL Configuration: Site URL = `https://<web>`; Redirect URLs
     = `https://<web>/**`.
   - **Confirmation template.** Authentication, Emails, Confirm signup: paste
     `supabase/templates/confirmation.html` (its link opens `/auth/confirm`, which accepts only
     sign-up confirmation tokens). Keep "Confirm email" enabled.
   - **Vault.** Create the two secrets in the **Vault UI** (Integrations, Vault, Add new
     secret), not in the SQL editor: `drain_url` = `https://<api>/internal/jobs/drain` and
     `drain_secret` = the `DRAIN_SECRET` value. The SQL editor keeps every query you run, so a
     `vault.create_secret('<value>', ...)` statement would leave the secret in its history.
     Create them before the first release: the pg_cron drain job (migration `0003`) reads
     both on every run and fails until they exist.
   - **Service-role key.** Project Settings, API Keys, the **legacy** `service_role` key (a
     JWT, `eyJ...`). Do not use a new `sb_secret_...` key: the api sends this key as
     `Authorization: Bearer <key>` to Storage and the Auth admin API and is built and tested
     for the JWT form, which an `sb_secret_` key is not.
   - **Anon key and URL.** The project URL (`https://<ref>.supabase.co`) and the legacy `anon`
     key, for Vercel below.
2. **Render API** (service, Environment). See `render.yaml` for the non-secret values.
   - `DATABASE_URL` (session pooler, `?sslmode=require`), `WEB_ORIGIN=https://<web>`,
     `SUPABASE_URL=https://<ref>.supabase.co`, `SUPABASE_SERVICE_ROLE_KEY` (legacy
     `service_role` JWT), `CREDENTIALS_MASTER_KEYS` (README "Credential master key"; keep an
     offline copy), `DRAIN_SECRET` (the same value as Vault `drain_secret`), and
     `SUPABASE_JWT_SECRET` only while the project still signs with the legacy HS256 secret.
     `PLATFORM_MONTHLY_CAP_USD` is optional.
   - With `ENVIRONMENT=prod` the api refuses to start, with one message listing every problem
     (never a value), when `DATABASE_URL` points at a loopback host, uses port 6543 or lacks
     `sslmode=require` (or `verify-ca` / `verify-full`), `WEB_ORIGIN` is not a bare `https://`
     origin, `SUPABASE_URL` is not `https://`, `CORS_EXTRA_ORIGINS` is set, or `DRAIN_SECRET`,
     `SUPABASE_SERVICE_ROLE_KEY` or `CREDENTIALS_MASTER_KEYS` is missing. The deploy then
     fails instead of serving a broken api. Its CORS allows only `WEB_ORIGIN`.
3. **Vercel** (project, Settings, Environment Variables, Production)
   - `NEXT_PUBLIC_API_URL=https://<api>`, `NEXT_PUBLIC_SUPABASE_URL=https://<ref>.supabase.co`,
     `NEXT_PUBLIC_SUPABASE_ANON_KEY` (the anon key). A production build fails with a clear
     error when one of them is missing, or when the API or Supabase URL is not https or points
     at localhost.
   - Settings, Environment Variables: keep **"Automatically expose System Environment
     Variables"** on. The build guard reads `VERCEL_ENV` to know it is a production build;
     with it off the guard never runs.
   - Settings, Build and Deployment, Node.js Version: it must satisfy `engines` in
     `web/package.json` (currently `>=26 <27`). If Vercel does not offer such a version yet,
     the build cannot run there: wait for it, or change `engines` (and `.nvmrc`) to a
     version Vercel supports and re-run CI.
4. **GitHub `production` environment** (Settings, Environments, production)
   - Secrets: `MIGRATION_DATABASE_URL` (`?sslmode=require`), `SUPABASE_URL`,
     `SUPABASE_SERVICE_ROLE_KEY`, `RENDER_DEPLOY_HOOK_URL`, `RENDER_API_KEY`,
     `RENDER_SERVICE_ID`, `VERCEL_TOKEN`, `VERCEL_ORG_ID`, `VERCEL_PROJECT_ID`, `DRAIN_SECRET`
     and `API_BASE_URL=https://<api>`. `gh secret list --env production` lists the names,
     never the values.
   - Deployment branches and tags: choose "Selected branches and tags" and allow only `main`
     and your release tag pattern (for example `v*`), so no other branch or tag can run a job
     that reads these secrets. Protect those tags too (Settings, Rules, a tag ruleset that
     restricts creating, updating and deleting them).
5. **Operator shell** (exported for the session only, never written to a file in the repo)
   - `MIGRATION_DATABASE_URL` (`?sslmode=require`), `API_BASE_URL=https://<api>`, and
     `SEED_APIFY_TOKEN` only for the seed run. The token never goes to Render or the repo.

### Platform limits

- **Supabase Free pauses idle projects.** A Free project is paused after 7 days of
  inactivity; a paused project stops sign-in and the drain. Check the dashboard at least
  weekly (before launch too, while there is little traffic), and restore the project there if
  it shows as paused.
- **Database connection budget.** Each api instance opens at most `DB_POOL_SIZE` (3) +
  `DB_MAX_OVERFLOW` (2) SQLAlchemy connections, `JOBS_POOL_MAX_SIZE` (2) Procrastinate
  connections and 1 connection that holds the drain's advisory lock while a drain runs:
  **8 per instance** with the defaults (a drain that finds another one running opens its lock
  connection for a moment and closes it). Keep that, plus the release workflow (1 at a time),
  the operator scripts and any SQL editor sessions, under the session pooler's pool size
  (Database, Settings, Connection pooling). Lower these values before adding an instance.
  **Deploy-time peak:** during a release the migrate job (1), the old instance (8) and the new
  instance (8) can all be connected at once, about **17** plus any operator sessions: the pool
  size must cover that peak, not just one instance.

## 1. Run the automatic check

From `api/`, on an operator machine (never from CI against production):

```bash
DATABASE_URL="$MIGRATION_DATABASE_URL" \
API_BASE_URL='https://<your-render-service>.onrender.com' \
  uv run python scripts/go_live_check.py [--min-pool 50] [--timeout 120]
```

Use `MIGRATION_DATABASE_URL` (the session pooler URL of the `postgres` role that runs the
migrations, with `?sslmode=require`), not a restricted runtime role: the role must bypass RLS
and be allowed to `SET ROLE anon` / `SET ROLE authenticated` for the read probe. Otherwise the
exposed-schema check reports that it cannot probe.

The script is read-only: it opens a read-only database transaction and sends one
`GET /api/v1/public/health`. It prints one line per check, `PASS`, `FAIL` or `MANUAL`, and
exits 1 when anything FAILs. Each check runs on its own: a database error (a missing table,
no privilege on `cron`) or a bad `API_BASE_URL` is a FAIL line with a short reason, and the
other checks still run. Fix every FAIL and re-run until it exits 0. Secrets are never
printed; keep the URLs in your shell, not in a file in the repo.

| Check | PASS when | If it FAILs |
| --- | --- | --- |
| migrations (runs first) | `app.alembic_version` is the Alembic head | run the release workflow (`migrate-deploy.yml`) |
| pool size | at least `--min-pool` (50) active pool Listings (not manual, not private, not expired) | run the seed (step 2.6) |
| pg_cron drain | job `careerlaunch-drain` exists and succeeded in the last 30 minutes (`cron.job_run_details`). MANUAL when the database has no `cron` schema | the Vault secrets (section 0), then re-run the migrations |
| drain HTTP result | pg_net's `net._http_response` has a 2xx (the drain answers 202) from the last 30 minutes. MANUAL when that table does not exist (the health-drain workflow covers it) | its `status_code` / `error_msg`, then the Render logs |
| API health | `GET /api/v1/public/health` returns 200 | Render dashboard: service logs (a prod config problem is one startup message), env vars, last deploy |
| exposed schema | `scripts/check_exposed_schema.py` finds nothing, including a real read as `anon` and `authenticated` of every `app` table, view, materialized or foreign table (each must be refused with a permission error) | the violation names the object; fix it with a migration |
| daily schedules | the four Listing maintenance rows (`listings.expire`, `listings.purge`, `listings.evict`, `listings.quota_check`) and the retention row (`core.purge_history`) exist, are not paused and none is more than 2 hours overdue | re-run the migrations; unpause with `UPDATE app.schedules SET paused = false WHERE kind = '<kind>' AND owner_id IS NULL`; overdue means the drain is not running |
| job backlog | no `job_outbox` row older than 15 minutes and no `todo` job due more than 1 hour ago | the drain is not running or failing: check the pg_cron job, the health-drain workflow and the Render logs |

## 2. Manual steps

The script prints these as MANUAL lines too.

1. **Drain health workflow is green.**
   `gh run list --workflow health-drain.yml --limit 5`; the latest run must be
   `completed / success`. If not, `gh run view <run-id> --log` shows the HTTP status of
   `/internal/health` and of the backup drain.
2. **The credentials master key has an offline copy.** `CREDENTIALS_MASTER_KEYS` (Render env)
   must also be in the owner's password manager. Without it every stored Provider Key is
   unreadable (README "Credential master key").
3. **Render free instance hours stay within the limit.** Render dashboard, Billing, Free
   usage: this month's instance hours must stay under 750. The 5-minute drain keeps the one
   service awake (about 744 hours a month), so there must be no second free service.
4. **A backup was taken.** Supabase Free has no automatic backups. The `pg_dump` major
   version must be at least the server's (`select version();`; Supabase runs Postgres 17, so
   use `pg_dump` 17 or later; `pg_dump --version`):

   ```bash
   pg_dump "$MIGRATION_DATABASE_URL" --schema=app --schema=auth --format=custom --no-owner \
     --file careerlaunch-$(date +%Y%m%d).dump
   ```

   `auth` holds the sign-in users that `app.accounts` points at. Keep the file offline (it
   holds Student data). **Storage files (Resumes, Documents) are not in the dump**: download
   the private bucket from the Storage dashboard (or with the Supabase CLI) and keep it with
   the dump, or accept that a restore loses them.

   **Restoring.**
   - Before restoring `app` into a fresh database (or a fresh Supabase project before any
     migration), enable `pg_trgm`, which the search index needs:
     `CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA extensions;` (on plain Postgres,
     `CREATE EXTENSION IF NOT EXISTS pg_trgm;`).
   - `app`: `pg_restore --no-owner --schema=app --dbname "<target URL>" careerlaunch-<date>.dump`.
     Then run `uv run python scripts/check_exposed_schema.py` against it.
   - `auth` belongs to Supabase: never recreate its tables. Restore its rows only, into an
     existing Supabase project whose `auth` schema is already set up:
     `pg_restore --no-owner --data-only --schema=auth --dbname "<target URL>" careerlaunch-<date>.dump`.
     Restore `auth` before `app`'s data if both go into a project that already has the
     schema, so `app.accounts` finds its users.
   - The pg_cron drain job lives outside `app`, so it is not in the dump, and Alembic will not
     re-run migration `0003` (the restored `app.alembic_version` is already at head). Create the
     Vault secrets (section 0), then run the `DO` block of `upgrade()` in
     `api/migrations/versions/0003_pg_cron_drain.py` in the SQL editor (it holds no secret; it
     reads them from Vault). Check with `select jobname, schedule from cron.job;`.
5. **Production secrets are set.** Every item of the section 0 secrets checklist:
   - Render env: `CREDENTIALS_MASTER_KEYS`, `SUPABASE_SERVICE_ROLE_KEY` (the legacy
     `service_role` JWT, not `sb_secret_`), `DRAIN_SECRET` and the rest of section 0. A
     missing one stops the api at startup with a message naming it.
   - GitHub `production` environment: `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`,
     `MIGRATION_DATABASE_URL` and the rest of section 0
     (`gh secret list --env production` lists the names, never the values).
   - Supabase: custom SMTP and the raised email rate limit, Site URL and Redirect URLs, the
     confirmation template, and the Vault secrets created in the Vault UI.
   - `SEED_APIFY_TOKEN` only in your shell for the seed run; never in Render or the repo.
6. **Seed the pool.** From `api/`, against the production database:

   ```bash
   DATABASE_URL="$MIGRATION_DATABASE_URL" SEED_APIFY_TOKEN=... \
     uv run python scripts/seed_pool.py \
     --role "Backend Engineering Intern" --location "Bengaluru, Karnataka, India"
   ```

   Without `DATABASE_URL` the script writes to your local database instead. Repeat with
   other roles or locations until the pool-size check passes.

## 3. What keeps running after launch

- **Retention** (`core.purge_history`, daily at about 03:30 UTC): deletes finished background
  jobs and leaked outbox rows after `JOB_HISTORY_RETENTION_DAYS` (7) and ops events after
  `OPS_EVENTS_RETENTION_DAYS` (90). It never deletes unfinished jobs, `admin_audit` or Student
  data, and records a counts-only `core.purge_history` ops event each run.
- **Listing maintenance** (03:00 to 03:15 UTC): expiry, purge, eviction to the pool cap and the
  database quota alert (README "Expiry, eviction and takedown").
- **Drain health** (`health-drain.yml`, every 15 minutes): a failed run emails the owner.
- **Manual Listings**: each Student may hold at most `MANUAL_LISTINGS_MAX` (200) jobs added
  from other sites.

Isolation, the anon-key lockout and the performance budgets are enforced in CI on every push:
`tests/test_isolation.py` (every id route, with a completeness guard), `tests/test_db_roles.py`
and the exposed-schema check, and the search (500 ms) and feed (2 s) budgets, strict when
`CI=true`.
