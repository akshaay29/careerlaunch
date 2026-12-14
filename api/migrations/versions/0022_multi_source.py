"""Multi-source collection: company boards, aggregators, passes, cross-source fingerprint
(spec-multi-source-collection).

* ``sources``: one row per new provider, enabled: the five ATS job-board APIs (greenhouse,
  lever, ashby, smartrecruiters, workable) and three remote-job aggregators (remoteok,
  himalayas, jobicy).
* ``company_boards`` (owned by ``listings``, global, RLS): the registry of public company
  career boards, seeded from ``migrations/data/0022_company_boards.json``, a frozen snapshot
  of the registry (639 boards verified live on 2026-12-14; later additions to
  ``app/modules/listings/data/company_boards.json`` go in with the admin script, never by
  editing this snapshot). ``id`` is the board job's cursor; ``consecutive_failures`` (at
  most one per pass, ``last_failed_pass_id``) reaching ``BOARD_DISABLE_AFTER_FAILURES``
  disables the board when its Source's pass succeeds.
* ``source_passes`` (owned by ``listings``, global, RLS): one row per collection pass and
  Source, with board counts; ``succeeded`` set when the pass ends. ``last_board_id`` is the
  highest board id counted, so a repeated job never counts a board twice. Unseen expiry of
  board and aggregator Listings counts only succeeded passes.
* ``listings.fingerprint``: the cross-source duplicate key (company|title|location bucket),
  indexed where the Listing is active. Existing rows get one on their next upsert.
* Two global (``owner_id`` NULL) ``schedules`` rows: ``listings.collect_boards`` daily at
  00:30 UTC and ``listings.collect_aggregators`` every 12 hours from 00:45 UTC.

Revision ID: 0022_multi_source
Revises: 0021_retention
Create Date: 2026-12-14
"""

import json
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

from migrations.helpers import create_app_table_rls

revision: str = "0022_multi_source"
down_revision: str | None = "0021_retention"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_SOURCES = (
    ("greenhouse", "Greenhouse"),
    ("lever", "Lever"),
    ("ashby", "Ashby"),
    ("smartrecruiters", "SmartRecruiters"),
    ("workable", "Workable"),
    ("remoteok", "Remote OK"),
    ("himalayas", "Himalayas"),
    ("jobicy", "Jobicy"),
)
ATS = ("greenhouse", "lever", "ashby", "smartrecruiters", "workable")
CATEGORIES = ("big", "startup", "indian", "remote_first")
REGISTRY = Path(__file__).resolve().parents[1] / "data" / "0022_company_boards.json"

# (task, schedule id, first slot after midnight UTC, interval)
SCHEDULES = (
    ("listings.collect_boards", "0193a6c0-0000-7000-8000-000000000022", "30 minutes", "24 hours"),
    (
        "listings.collect_aggregators",
        "0193a6c0-0000-7000-8000-000000000023",
        "45 minutes",
        "12 hours",
    ),
)


def _registry() -> list[dict[str, str]]:
    rows = json.loads(REGISTRY.read_text(encoding="utf-8"))
    seen: set[tuple[str, str]] = set()
    out = []
    for row in rows:
        key = (row["ats"], row["slug"])
        if row["ats"] not in ATS or row["category"] not in CATEGORIES or key in seen:
            raise ValueError(f"bad registry row {key}")
        seen.add(key)
        out.append(
            {
                "ats": row["ats"],
                "slug": row["slug"],
                "company_name": row["company_name"],
                "category": row["category"],
            }
        )
    return out


def upgrade() -> None:
    values = ", ".join(f"('{source}', '{label}', true)" for source, label in NEW_SOURCES)
    op.execute(
        f"INSERT INTO app.sources (id, label, enabled) VALUES {values} "
        "ON CONFLICT (id) DO NOTHING"
    )

    op.execute(
        f"""
        CREATE TABLE app.company_boards (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            ats text NOT NULL,
            slug text NOT NULL,
            company_name text NOT NULL,
            category text NOT NULL,
            enabled boolean NOT NULL DEFAULT true,
            last_ok_at timestamptz,
            last_error text,
            consecutive_failures integer NOT NULL DEFAULT 0,
            last_failed_pass_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT company_boards_ats_fkey FOREIGN KEY (ats)
                REFERENCES app.sources (id) ON DELETE RESTRICT,
            CONSTRAINT company_boards_ats_check CHECK (ats IN ({", ".join(f"'{a}'" for a in ATS)})),
            CONSTRAINT company_boards_category_check
                CHECK (category IN ({", ".join(f"'{c}'" for c in CATEGORIES)})),
            CONSTRAINT company_boards_slug_check CHECK (char_length(slug) BETWEEN 1 AND 200),
            CONSTRAINT company_boards_company_name_check
                CHECK (char_length(company_name) BETWEEN 1 AND 200),
            CONSTRAINT company_boards_last_error_check
                CHECK (last_error IS NULL OR char_length(last_error) <= 200),
            CONSTRAINT company_boards_failures_check CHECK (consecutive_failures >= 0),
            CONSTRAINT company_boards_ats_slug_key UNIQUE (ats, slug)
        )
        """
    )
    create_app_table_rls("company_boards")
    boards = sa.table(
        "company_boards",
        sa.column("ats", sa.Text),
        sa.column("slug", sa.Text),
        sa.column("company_name", sa.Text),
        sa.column("category", sa.Text),
        schema="app",
    )
    op.bulk_insert(boards, _registry())

    op.execute(
        """
        CREATE TABLE app.source_passes (
            id uuid PRIMARY KEY,
            pass_id uuid NOT NULL,
            source text NOT NULL,
            started_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            ok integer NOT NULL DEFAULT 0,
            failed integer NOT NULL DEFAULT 0,
            succeeded boolean,
            last_board_id bigint NOT NULL DEFAULT 0,
            CONSTRAINT source_passes_source_fkey FOREIGN KEY (source)
                REFERENCES app.sources (id) ON DELETE CASCADE,
            CONSTRAINT source_passes_counts_check CHECK (ok >= 0 AND failed >= 0),
            CONSTRAINT source_passes_pass_source_key UNIQUE (pass_id, source)
        )
        """
    )
    create_app_table_rls("source_passes")
    op.execute(
        "CREATE INDEX source_passes_succeeded_idx ON app.source_passes "
        "(source, started_at DESC) WHERE succeeded"
    )

    op.execute("ALTER TABLE app.listings ADD COLUMN fingerprint text")
    op.execute(
        "ALTER TABLE app.listings ADD CONSTRAINT listings_fingerprint_check "
        "CHECK (fingerprint IS NULL OR char_length(fingerprint) <= 400)"
    )
    op.execute(
        "CREATE INDEX listings_fingerprint_idx ON app.listings (fingerprint) "
        "WHERE expired_at IS NULL AND fingerprint IS NOT NULL"
    )
    # The unseen-expiry scan of board and aggregator Listings.
    op.execute(
        "CREATE INDEX listings_source_last_seen_idx ON app.listings (source, last_seen_at) "
        "WHERE expired_at IS NULL"
    )

    for task, schedule_id, offset, interval in SCHEDULES:
        op.execute(
            f"""
            INSERT INTO app.schedules (id, kind, owner_id, next_run_at, "interval")
            SELECT '{schedule_id}', '{task}', NULL,
                   -- The first slot still ahead (a 12 h schedule may be two slots on).
                   CASE WHEN t.slot > now() THEN t.slot
                        ELSE t.slot + interval '{interval}' * (floor(
                            extract(epoch FROM now() - t.slot)
                            / extract(epoch FROM interval '{interval}')) + 1)
                   END,
                   interval '{interval}'
            FROM (
                SELECT (date_trunc('day', now() AT TIME ZONE 'UTC') + interval '{offset}')
                       AT TIME ZONE 'UTC' AS slot
            ) t
            ON CONFLICT ON CONSTRAINT schedules_kind_owner_key DO NOTHING
            """
        )


def downgrade() -> None:
    sources = ", ".join(f"'{source}'" for source, _ in NEW_SOURCES)
    # Never silently drop a Listing a Student pinned or tracks.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.listings
                       WHERE source IN ({sources}) AND pin_count > 0) THEN
                RAISE EXCEPTION 'downgrade 0022: pinned or tracked Listings of the new sources exist';
            END IF;
        END $$
        """
    )
    for task, _, _, _ in SCHEDULES:
        op.execute(f"DELETE FROM app.schedules WHERE kind = '{task}' AND owner_id IS NULL")
    op.execute("DROP INDEX IF EXISTS app.listings_source_last_seen_idx")
    op.execute("DROP INDEX IF EXISTS app.listings_fingerprint_idx")
    op.execute("ALTER TABLE app.listings DROP CONSTRAINT IF EXISTS listings_fingerprint_check")
    op.execute("ALTER TABLE app.listings DROP COLUMN IF EXISTS fingerprint")
    op.execute("DROP TABLE IF EXISTS app.source_passes")
    op.execute("DROP TABLE IF EXISTS app.company_boards")
    # Listings of these sources reference them (ON DELETE RESTRICT): remove them first.
    op.execute(f"DELETE FROM app.listings WHERE source IN ({sources})")
    op.execute(f"DELETE FROM app.sources WHERE id IN ({sources})")
