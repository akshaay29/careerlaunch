"""Only new jobs, and Refresh now for every source (spec-refresh-incremental).

* ``provider_runs.hit_limit`` (boolean, default false): the run returned exactly its
  ``max_items`` items, so it may have been cut off (Settings says there may be more jobs).
  ``window_from`` (date): the first posting date a Wellfound run asked for; ``oldest_posted_at``:
  the oldest posting date it returned (together: where the next window starts after a limited
  run). Both nullable; a constant default makes ``hit_limit`` metadata-only too.
* ``personal_sources.enabled_since``: when the Student last turned the Source on. Their rows
  were expired while it was off, so a new run reads the whole window again and a Naukri state
  key never outlives a toggle. Backfilled from ``updated_at`` for the rows that are on now.
* ``provider_runs`` takes a purpose ``unstop``: the one-Student Unstop read of "Refresh now" is
  tracked like a run (``starting`` to ``succeeded`` / ``failed``) but has no Apify run and no
  charge, so the two checks that demand an Apify run id and a positive charge exempt it.
  Nothing is scheduled or enqueued here: the ``listings.refresh_unstop`` job exists only when
  a Student presses "Refresh now".

``lock_timeout`` keeps a busy table from queueing the app behind the migration.

Revision ID: 0028_refresh_incremental
Revises: 0027_personal_sources
Create Date: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0028_refresh_incremental"
down_revision: str | None = "0027_personal_sources"
REFRESH_TASK = "listings.refresh_unstop"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "ALTER TABLE app.provider_runs "
        "ADD COLUMN hit_limit boolean NOT NULL DEFAULT false, "
        "ADD COLUMN window_from date, "
        "ADD COLUMN oldest_posted_at timestamptz"
    )
    op.execute("ALTER TABLE app.personal_sources ADD COLUMN enabled_since timestamptz")
    op.execute("UPDATE app.personal_sources SET enabled_since = updated_at WHERE enabled")
    op.execute(
        "ALTER TABLE app.provider_runs "
        "DROP CONSTRAINT provider_runs_purpose_check, "
        "ADD CONSTRAINT provider_runs_purpose_check "
        "CHECK (purpose IN ('jobs', 'naukri', 'wellfound', 'unstop')), "
        "DROP CONSTRAINT provider_runs_running_has_run_id_check, "
        "ADD CONSTRAINT provider_runs_running_has_run_id_check "
        "CHECK (purpose = 'unstop' OR status NOT IN ('running', 'succeeded') "
        "OR apify_run_id IS NOT NULL), "
        "DROP CONSTRAINT provider_runs_caps_check, "
        "ADD CONSTRAINT provider_runs_caps_check "
        "CHECK (max_items > 0 AND (max_charge_usd > 0 OR purpose = 'unstop'))"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # The older code has no such task: a deferred job would fail there.
    op.execute(f"DELETE FROM app.job_outbox WHERE task = '{REFRESH_TASK}'")
    op.execute(
        "DELETE FROM app.procrastinate_jobs "
        f"WHERE task_name = '{REFRESH_TASK}' AND status = 'todo'"
    )
    op.execute("DELETE FROM app.provider_runs WHERE purpose = 'unstop'")
    op.execute(
        "ALTER TABLE app.provider_runs "
        "DROP CONSTRAINT provider_runs_purpose_check, "
        "ADD CONSTRAINT provider_runs_purpose_check "
        "CHECK (purpose IN ('jobs', 'naukri', 'wellfound')), "
        "DROP CONSTRAINT provider_runs_running_has_run_id_check, "
        "ADD CONSTRAINT provider_runs_running_has_run_id_check "
        "CHECK (status NOT IN ('running', 'succeeded') OR apify_run_id IS NOT NULL), "
        "DROP CONSTRAINT provider_runs_caps_check, "
        "ADD CONSTRAINT provider_runs_caps_check "
        "CHECK (max_items > 0 AND max_charge_usd > 0)"
    )
    op.execute("ALTER TABLE app.personal_sources DROP COLUMN IF EXISTS enabled_since")
    op.execute(
        "ALTER TABLE app.provider_runs "
        "DROP COLUMN IF EXISTS oldest_posted_at, "
        "DROP COLUMN IF EXISTS window_from, "
        "DROP COLUMN IF EXISTS hit_limit"
    )
