"""Indeed India as a personal source (spec-indeed-source).

* ``sources``: ``indeed`` "Indeed", enabled. Its Listings are private to the Student who turned
  the Source on, like Naukri's.
* ``personal_sources_source_check`` and ``provider_runs_purpose_check`` take ``indeed`` (a
  personal run's purpose is its Source id).
* ``listings.flags text[]`` (nullable, no default: metadata-only): neutral notes shown beside the
  pay, ``low_pay`` (the stated pay is under INR 10,000 a month) and ``bond`` (the text mentions a
  service bond). A CHECK keeps the values to those two.

The hourly ``listings.personal_sources_sweep`` (0027) already covers every Apify personal
Source, so no schedule row is added, and nothing is enqueued or backfilled here.

``lock_timeout`` keeps a busy table from queueing the app behind the migration.

Revision ID: 0030_indeed_source
Revises: 0028_refresh_incremental
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0030_indeed_source"
# The integrator re-points this to 0029_apify_key_pool when that branch merges (the task's
# agreed order); on its own branch the chain continues from the current head.
down_revision: str | None = "0028_refresh_incremental"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TASK = "listings.collect_indeed"
OLD_PERSONAL = ("naukri", "wellfound", "unstop")
OLD_PURPOSES = ("jobs", "naukri", "wellfound", "unstop")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "INSERT INTO app.sources (id, label, enabled) VALUES ('indeed', 'Indeed', true) "
        "ON CONFLICT (id) DO NOTHING"
    )
    op.execute(
        "ALTER TABLE app.personal_sources "
        "DROP CONSTRAINT personal_sources_source_check, "
        "ADD CONSTRAINT personal_sources_source_check "
        f"CHECK (source IN ({_in((*OLD_PERSONAL, 'indeed'))}))"
    )
    op.execute(
        "ALTER TABLE app.provider_runs "
        "DROP CONSTRAINT provider_runs_purpose_check, "
        "ADD CONSTRAINT provider_runs_purpose_check "
        f"CHECK (purpose IN ({_in((*OLD_PURPOSES, 'indeed'))}))"
    )
    op.execute("ALTER TABLE app.listings ADD COLUMN flags text[]")
    op.execute(
        "ALTER TABLE app.listings ADD CONSTRAINT listings_flags_check "
        "CHECK (flags <@ ARRAY['low_pay', 'bond']::text[]) NOT VALID"
    )
    op.execute("ALTER TABLE app.listings VALIDATE CONSTRAINT listings_flags_check")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.listings WHERE source = 'indeed' AND pin_count > 0) THEN
                RAISE EXCEPTION 'downgrade 0030: tracked Listings of Indeed exist';
            END IF;
        END
        $$
        """
    )
    # The older code has no such task: a deferred job would fail there.
    op.execute(f"DELETE FROM app.job_outbox WHERE task = '{TASK}'")
    op.execute(
        f"DELETE FROM app.procrastinate_jobs WHERE task_name = '{TASK}' AND status = 'todo'"
    )
    op.execute("ALTER TABLE app.listings DROP CONSTRAINT IF EXISTS listings_flags_check")
    op.execute("ALTER TABLE app.listings DROP COLUMN IF EXISTS flags")
    op.execute("DELETE FROM app.provider_runs WHERE purpose = 'indeed'")
    op.execute("DELETE FROM app.personal_sources WHERE source = 'indeed'")
    op.execute(
        "ALTER TABLE app.provider_runs "
        "DROP CONSTRAINT provider_runs_purpose_check, "
        "ADD CONSTRAINT provider_runs_purpose_check "
        f"CHECK (purpose IN ({_in(OLD_PURPOSES)}))"
    )
    op.execute(
        "ALTER TABLE app.personal_sources "
        "DROP CONSTRAINT personal_sources_source_check, "
        "ADD CONSTRAINT personal_sources_source_check "
        f"CHECK (source IN ({_in(OLD_PERSONAL)}))"
    )
    op.execute("DELETE FROM app.source_passes WHERE source = 'indeed'")
    # Listings reference their Source (ON DELETE RESTRICT): remove them first.
    op.execute("DELETE FROM app.listings WHERE source = 'indeed'")
    op.execute("DELETE FROM app.sources WHERE id = 'indeed'")
