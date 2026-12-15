"""Feed quality (spec-feed-quality).

* ``listings.quality_version`` (smallint, NULL = never refined): the refinement rules a row
  was last written with (the job type inferred from the title, a missing fingerprint filled
  in). Ingest writes 1; the ``listings.backfill_quality`` chain refines and marks NULL rows
  only, so it never overwrites an ingest. A partial index finds the rows still to do.
* Two global hourly ``schedules`` rows, both first due two hours after the migration, so the
  old release (which has neither task; its scheduler would pause an unknown kind) is long
  gone by then; nothing is queued by this migration itself:

  * ``listings.quality_sweep``: while a Listing has no ``quality_version`` it enqueues the
    backfill chain;
  * ``matching.rescore_sweep``: marks stale every Student with a stored score of an older
    Match Score algorithm (algo 3 ships with this release), so everyone is re-scored once by
    the new code.

Adding a nullable column with no default is metadata-only.

Revision ID: 0024_feed_quality
Revises: 0023_experience_batch
Create Date: 2026-12-15
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0024_feed_quality"
down_revision: str | None = "0023_experience_batch"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

QUALITY_SWEEP_TASK = "listings.quality_sweep"
RESCORE_SWEEP_TASK = "matching.rescore_sweep"
# (…024 is 0023's levels sweep.)
SCHEDULES = (
    (QUALITY_SWEEP_TASK, "0193a6c0-0000-7000-8000-000000000025"),
    (RESCORE_SWEEP_TASK, "0193a6c0-0000-7000-8000-000000000026"),
)


def upgrade() -> None:
    op.execute("ALTER TABLE app.listings ADD COLUMN quality_version smallint")
    op.execute(
        "ALTER TABLE app.listings ADD CONSTRAINT listings_quality_version_check "
        "CHECK (quality_version > 0)"
    )
    op.execute(
        "CREATE INDEX listings_quality_pending_idx ON app.listings (id) "
        "WHERE quality_version IS NULL"
    )
    for kind, schedule_id in SCHEDULES:
        op.execute(
            f"""
            INSERT INTO app.schedules (id, kind, owner_id, next_run_at, "interval")
            VALUES ('{schedule_id}', '{kind}', NULL,
                    date_trunc('hour', now()) + interval '2 hours', interval '1 hour')
            ON CONFLICT ON CONSTRAINT schedules_kind_owner_key DO NOTHING
            """
        )


def downgrade() -> None:
    kinds = ", ".join(f"'{kind}'" for kind, _ in SCHEDULES)
    op.execute(f"DELETE FROM app.schedules WHERE kind IN ({kinds}) AND owner_id IS NULL")
    op.execute(
        "DELETE FROM app.job_outbox WHERE task IN ('listings.backfill_quality', "
        f"{kinds})"
    )
    op.execute("DROP INDEX IF EXISTS app.listings_quality_pending_idx")
    op.execute(
        "ALTER TABLE app.listings "
        "DROP CONSTRAINT IF EXISTS listings_quality_version_check, "
        "DROP COLUMN IF EXISTS quality_version"
    )
