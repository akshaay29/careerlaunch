"""Fresher polish (spec-fresher-polish).

* ``listings.senior_title`` (boolean): the title carries a seniority marker
  (``listings.relevance.senior_marker``). NULL = not computed yet, read as not senior. Ingest
  writes it; the existing hourly ``listings.quality_sweep`` (run by the new code) refines
  every row of an older ``quality_version`` (QUALITY_VERSION 2: contract titles and this
  marker), so nothing is scheduled or enqueued here.
* ``listings_job_type_check`` adds ``contract``. Dropped and re-added ``NOT VALID``, then
  validated. The ALTER holds an ACCESS EXCLUSIVE lock on ``app.listings`` for the catalog
  change and ``VALIDATE`` scans the table; accepted, as the table is small (about 1,100 rows)
  and ``lock_timeout`` bounds the wait.
* ``listings_quality_pending_idx`` is rebuilt for "never refined or refined by older rules".
* ``applications.personal_deadline`` and ``applications.follow_up_on`` (date): the Student's
  own deadline and follow-up date for a saved job.
* ``app.listing_dismissals``: the Listings a Student marked "Not interested" (owned by
  ``matching``), forced RLS, CASCADE from ``accounts`` and ``listings``.

New columns are nullable with no default (metadata-only). ``lock_timeout`` keeps a busy table
from queueing the app behind the migration (it fails and is retried instead).

Revision ID: 0026_fresher_polish
Revises: 0025_feed_ux
Create Date: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op

from migrations.helpers import create_app_table_rls

revision: str = "0026_fresher_polish"
down_revision: str | None = "0025_feed_ux"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

QUALITY_VERSION = 2


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE app.listings ADD COLUMN senior_title boolean")
    op.execute(
        "ALTER TABLE app.listings "
        "DROP CONSTRAINT listings_job_type_check, "
        "ADD CONSTRAINT listings_job_type_check "
        "CHECK (job_type IS NULL OR job_type IN ('internship', 'full_time', 'contract')) "
        "NOT VALID"
    )
    op.execute("ALTER TABLE app.listings VALIDATE CONSTRAINT listings_job_type_check")
    op.execute("DROP INDEX IF EXISTS app.listings_quality_pending_idx")
    op.execute(
        "CREATE INDEX listings_quality_pending_idx ON app.listings (id) "
        f"WHERE quality_version IS NULL OR quality_version < {QUALITY_VERSION}"
    )
    op.execute(
        "ALTER TABLE app.applications "
        "ADD COLUMN personal_deadline date, "
        "ADD COLUMN follow_up_on date"
    )
    op.execute(
        """
        CREATE TABLE app.listing_dismissals (
            owner_id uuid NOT NULL,
            listing_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT listing_dismissals_pkey PRIMARY KEY (owner_id, listing_id),
            CONSTRAINT listing_dismissals_owner_id_fkey FOREIGN KEY (owner_id)
                REFERENCES app.accounts (id) ON DELETE CASCADE,
            CONSTRAINT listing_dismissals_listing_id_fkey FOREIGN KEY (listing_id)
                REFERENCES app.listings (id) ON DELETE CASCADE
        )
        """
    )
    create_app_table_rls("listing_dismissals")
    # The FK lookup of ON DELETE CASCADE (purge, eviction and takedown delete Listings).
    op.execute(
        "CREATE INDEX listing_dismissals_listing_id_idx ON app.listing_dismissals (listing_id)"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE IF EXISTS app.listing_dismissals")
    op.execute(
        "ALTER TABLE app.applications "
        "DROP COLUMN IF EXISTS follow_up_on, "
        "DROP COLUMN IF EXISTS personal_deadline"
    )
    op.execute("DROP INDEX IF EXISTS app.listings_quality_pending_idx")
    op.execute(
        "CREATE INDEX listings_quality_pending_idx ON app.listings (id) "
        "WHERE quality_version IS NULL"
    )
    # Retyped rows lose their refinement too, so the older rules type them again.
    op.execute(
        "UPDATE app.listings SET job_type = NULL, quality_version = NULL "
        "WHERE job_type = 'contract'"
    )
    op.execute(
        "ALTER TABLE app.listings "
        "DROP CONSTRAINT listings_job_type_check, "
        "ADD CONSTRAINT listings_job_type_check "
        "CHECK (job_type IS NULL OR job_type IN ('internship', 'full_time'))"
    )
    op.execute("ALTER TABLE app.listings DROP COLUMN IF EXISTS senior_title")
