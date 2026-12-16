"""Feed UX (spec-feed-ux).

* ``listings.description`` (text, at most 2,500 characters) and
  ``listings.description_trimmed`` (boolean): the bounded, cleaned plain text the listing
  page shows (amends AD-7; non-allowlisted Sources such as LinkedIn keep a 500-character
  excerpt). NULL = not saved yet: the next normal collection fills it, nothing is re-fetched
  for it. The length CHECK is added ``NOT VALID`` then validated (``VALIDATE`` takes only
  a SHARE UPDATE EXCLUSIVE lock; the column is new, so every row is NULL).
* ``match_state.feed_last_visit_at`` and ``match_state.feed_new_since``: the Student's last
  feed visit and the "new since your last visit" baseline of the current visit.
* ``match_scores.first_scored_at``: when the score row was first stored (kept on update). A
  card is new when ``GREATEST(first_seen_at, first_scored_at)`` is after the baseline, so a
  Listing first scored for the Student after their last visit counts as new even when the
  pool saw it earlier. NULL for rows stored before 0025 (read as ``first_seen_at``).

All nullable with no default: metadata-only. ``lock_timeout`` keeps a busy table from
queueing the app behind the migration (it fails and is retried instead). Nothing is
scheduled or enqueued.

Revision ID: 0025_feed_ux
Revises: 0024_feed_quality
Create Date: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0025_feed_ux"
down_revision: str | None = "0024_feed_quality"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DESCRIPTION_MAX_CHARS = 2500


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "ALTER TABLE app.listings "
        "ADD COLUMN description text, "
        "ADD COLUMN description_trimmed boolean"
    )
    op.execute(
        "ALTER TABLE app.listings ADD CONSTRAINT listings_description_check "
        f"CHECK (char_length(description) <= {DESCRIPTION_MAX_CHARS}) NOT VALID"
    )
    op.execute("ALTER TABLE app.listings VALIDATE CONSTRAINT listings_description_check")
    op.execute(
        "ALTER TABLE app.match_state "
        "ADD COLUMN feed_last_visit_at timestamptz, "
        "ADD COLUMN feed_new_since timestamptz"
    )
    op.execute("ALTER TABLE app.match_scores ADD COLUMN first_scored_at timestamptz")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE app.match_scores DROP COLUMN IF EXISTS first_scored_at")
    op.execute(
        "ALTER TABLE app.match_state "
        "DROP COLUMN IF EXISTS feed_new_since, "
        "DROP COLUMN IF EXISTS feed_last_visit_at"
    )
    op.execute(
        "ALTER TABLE app.listings "
        "DROP CONSTRAINT IF EXISTS listings_description_check, "
        "DROP COLUMN IF EXISTS description_trimmed, "
        "DROP COLUMN IF EXISTS description"
    )
