"""Feed UX (spec-feed-ux).

* ``listings.description`` (text, at most 2,500 characters) and
  ``listings.description_trimmed`` (boolean): the bounded, cleaned plain text the listing
  page shows (amends AD-7; LinkedIn keeps a 500-character excerpt). NULL = not saved yet:
  the next normal collection fills it, nothing is re-fetched for it.
* ``match_state.feed_last_visit_at`` and ``match_state.feed_new_since``: the Student's last
  feed visit and the "new since your last visit" baseline of the current visit.

All nullable with no default: metadata-only. Nothing is scheduled or enqueued.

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
    op.execute(
        "ALTER TABLE app.listings "
        "ADD COLUMN description text, "
        "ADD COLUMN description_trimmed boolean"
    )
    op.execute(
        "ALTER TABLE app.listings ADD CONSTRAINT listings_description_check "
        f"CHECK (char_length(description) <= {DESCRIPTION_MAX_CHARS})"
    )
    op.execute(
        "ALTER TABLE app.match_state "
        "ADD COLUMN feed_last_visit_at timestamptz, "
        "ADD COLUMN feed_new_since timestamptz"
    )


def downgrade() -> None:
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
