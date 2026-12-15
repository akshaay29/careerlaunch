"""Experience level and graduation batch (spec-experience-and-batch-filter).

* ``listings.experience_min_years`` / ``experience_max_years`` (smallint, NULL = not
  stated): the years of experience the role asks for, 0-30, the max never below the min and
  only with one.
* ``listings.eligible_batches`` (smallint[], NULL = no batch information, never empty): the
  graduation years the role is open to, 1-10 years of 2000-2100, sorted and distinct.
* ``listings.levels_source`` (text, NULL = never extracted): ``ingest`` when the values came
  from a collection's full text, ``lexeme`` when the backfill read them from the stored
  ``search_doc``. The backfill only ever touches NULL rows, so it never overwrites an ingest.
  A partial index finds the rows still to do.
* ``preferences.experience_max_years`` (smallint 0-3, NULL = Any), ``hide_unstated_experience``
  and ``batch_filter`` (boolean, default false). The graduation year is the existing
  ``preferences.batch_year`` (0008).
* A global hourly ``schedules`` row, ``listings.levels_sweep``: while any Listing has no
  ``levels_source`` it enqueues the ``listings.backfill_levels`` chain. Its first run is an
  hour away, so the old release (which has no such task; its scheduler would pause the row
  as invalid) is long gone by then; the backfill is never queued by this migration itself.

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

SWEEP_TASK = "listings.levels_sweep"
# (…023 is 0022's collect_aggregators row.)
SWEEP_SCHEDULE_ID = "0193a6c0-0000-7000-8000-000000000024"
MAX_BATCHES = 10


def _sorted_distinct() -> str:
    """Each element strictly below the next (an array of at most ``MAX_BATCHES``); written
    out, since a CHECK cannot hold a subquery."""
    return "\n                AND ".join(
        f"(cardinality(eligible_batches) < {i + 1} "
        f"OR eligible_batches[{i}] < eligible_batches[{i + 1}])"
        for i in range(1, MAX_BATCHES)
    )


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.listings
            ADD COLUMN experience_min_years smallint,
            ADD COLUMN experience_max_years smallint,
            ADD COLUMN eligible_batches smallint[],
            ADD COLUMN levels_source text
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
        f"""
        ALTER TABLE app.listings ADD CONSTRAINT listings_eligible_batches_check CHECK (
            eligible_batches IS NULL
            OR (array_ndims(eligible_batches) = 1
                AND array_lower(eligible_batches, 1) = 1
                AND cardinality(eligible_batches) BETWEEN 1 AND {MAX_BATCHES}
                AND array_position(eligible_batches, NULL) IS NULL
                AND 2000 <= ALL (eligible_batches)
                AND 2100 >= ALL (eligible_batches)
                AND {_sorted_distinct()})
        )
        """
    )
    op.execute(
        "ALTER TABLE app.listings ADD CONSTRAINT listings_levels_source_check "
        "CHECK (levels_source IN ('ingest', 'lexeme'))"
    )
    op.execute(
        "CREATE INDEX listings_levels_pending_idx ON app.listings (id) "
        "WHERE levels_source IS NULL"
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
    op.execute(
        f"""
        INSERT INTO app.schedules (id, kind, owner_id, next_run_at, "interval")
        VALUES ('{SWEEP_SCHEDULE_ID}', '{SWEEP_TASK}', NULL,
                date_trunc('hour', now()) + interval '2 hours', interval '1 hour')
        ON CONFLICT ON CONSTRAINT schedules_kind_owner_key DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute(f"DELETE FROM app.schedules WHERE kind = '{SWEEP_TASK}' AND owner_id IS NULL")
    op.execute(
        "DELETE FROM app.job_outbox WHERE task IN ('listings.backfill_levels', "
        f"'{SWEEP_TASK}')"
    )
    op.execute(
        "ALTER TABLE app.preferences "
        "DROP CONSTRAINT IF EXISTS preferences_experience_max_years_check, "
        "DROP COLUMN IF EXISTS batch_filter, "
        "DROP COLUMN IF EXISTS hide_unstated_experience, "
        "DROP COLUMN IF EXISTS experience_max_years"
    )
    op.execute("DROP INDEX IF EXISTS app.listings_levels_pending_idx")
    op.execute(
        "ALTER TABLE app.listings "
        "DROP CONSTRAINT IF EXISTS listings_levels_source_check, "
        "DROP CONSTRAINT IF EXISTS listings_eligible_batches_check, "
        "DROP CONSTRAINT IF EXISTS listings_experience_check, "
        "DROP COLUMN IF EXISTS levels_source, "
        "DROP COLUMN IF EXISTS eligible_batches, "
        "DROP COLUMN IF EXISTS experience_max_years, "
        "DROP COLUMN IF EXISTS experience_min_years"
    )
