"""Experience level and graduation batch (spec-experience-and-batch-filter).

* ``listings.experience_min_years`` / ``experience_max_years`` (smallint, NULL = not
  stated): the years of experience the role asks for, 0-30, the max never below the min and
  only with one.
* ``listings.eligible_batches`` (smallint[], NULL = no batch information, never empty): the
  graduation years the role is open to, 1-10 years of 2000-2100.
* ``preferences.experience_max_years`` (smallint 0-3, NULL = Any), ``hide_unstated_experience``
  and ``batch_filter`` (boolean, default false). The graduation year is the existing
  ``preferences.batch_year`` (0008).
* One ``job_outbox`` row: the one-off ``listings.backfill_levels`` job, which fills the new
  Listing columns in batches from each row's ``search_doc`` lexemes (pool Listings never kept
  a description, AD-7) and re-enqueues itself with a cursor, so it fits the drain. The
  columns are added without a backfill here: Listings collected after the deploy get them
  from their full description at ingest.

Adding the columns is metadata-only (no default, or a constant one); the CHECK constraints
scan ``listings`` once (about 1-3k rows).

Revision ID: 0023_experience_batch
Revises: 0022_multi_source
Create Date: 2026-12-15
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0023_experience_batch"
down_revision: str | None = "0022_multi_source"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BACKFILL_TASK = "listings.backfill_levels"
BACKFILL_KEY = "listings.backfill_levels:system:0"


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.listings
            ADD COLUMN experience_min_years smallint,
            ADD COLUMN experience_max_years smallint,
            ADD COLUMN eligible_batches smallint[]
        """
    )
    op.execute(
        """
        ALTER TABLE app.listings ADD CONSTRAINT listings_experience_check CHECK (
            (experience_min_years IS NULL OR experience_min_years BETWEEN 0 AND 30)
            AND (experience_max_years IS NULL
                 OR (experience_min_years IS NOT NULL
                     AND experience_max_years BETWEEN experience_min_years AND 30))
        )
        """
    )
    op.execute(
        """
        ALTER TABLE app.listings ADD CONSTRAINT listings_eligible_batches_check CHECK (
            eligible_batches IS NULL
            OR (array_ndims(eligible_batches) = 1
                AND cardinality(eligible_batches) BETWEEN 1 AND 10
                AND array_position(eligible_batches, NULL) IS NULL
                AND 2000 <= ALL (eligible_batches)
                AND 2100 >= ALL (eligible_batches))
        )
        """
    )
    op.execute(
        """
        ALTER TABLE app.preferences
            ADD COLUMN experience_max_years smallint,
            ADD COLUMN hide_unstated_experience boolean NOT NULL DEFAULT false,
            ADD COLUMN batch_filter boolean NOT NULL DEFAULT false
        """
    )
    op.execute(
        "ALTER TABLE app.preferences ADD CONSTRAINT preferences_experience_max_years_check "
        "CHECK (experience_max_years BETWEEN 0 AND 3)"
    )
    # The one-off backfill (the drain flushes the outbox into Procrastinate). Its key is the
    # queueing lock, so a re-run of this migration never queues it twice while it waits.
    op.execute(
        f"""
        INSERT INTO app.job_outbox (id, task, key, queue, args)
        VALUES (gen_random_uuid(), '{BACKFILL_TASK}', '{BACKFILL_KEY}', 'default', '{{}}')
        """
    )


def downgrade() -> None:
    op.execute(f"DELETE FROM app.job_outbox WHERE task = '{BACKFILL_TASK}'")
    op.execute(
        "ALTER TABLE app.preferences "
        "DROP CONSTRAINT IF EXISTS preferences_experience_max_years_check, "
        "DROP COLUMN IF EXISTS batch_filter, "
        "DROP COLUMN IF EXISTS hide_unstated_experience, "
        "DROP COLUMN IF EXISTS experience_max_years"
    )
    op.execute(
        "ALTER TABLE app.listings "
        "DROP CONSTRAINT IF EXISTS listings_eligible_batches_check, "
        "DROP CONSTRAINT IF EXISTS listings_experience_check, "
        "DROP COLUMN IF EXISTS eligible_batches, "
        "DROP COLUMN IF EXISTS experience_max_years, "
        "DROP COLUMN IF EXISTS experience_min_years"
    )
