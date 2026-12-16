"""Personal sources and more boards (spec-personal-sources).

* ``sources``: ``naukri`` "Naukri", ``wellfound`` "Wellfound", ``unstop`` "Unstop", enabled.
  Their Listings are always private to the Student who turned the Source on.
* ``app.personal_sources``: one row per Student and personal Source (``enabled``, default
  off), an owner table with forced RLS, CASCADE from ``accounts``.
* ``provider_runs_purpose_check`` adds ``naukri`` and ``wellfound`` (a personal run's purpose
  is its Source id).
* ``listings.salary`` (text, at most 120 characters, NULL = not stated): the source's own pay
  text. Nullable with no default: metadata-only.
* ``company_boards``: the 108 verified boards of the frozen ``migrations/data/
  0027_company_boards.json`` (``ON CONFLICT DO NOTHING``: a board an admin already added is
  kept as it is).
* One global hourly ``schedules`` row, ``listings.personal_sources_sweep`` (id …027), first due
  two hours after the migration, so the old release (which has no such task; its scheduler
  would pause an unknown kind) is long gone by then. Nothing is enqueued here.

``lock_timeout`` keeps a busy table from queueing the app behind the migration.

Revision ID: 0027_personal_sources
Revises: 0026_fresher_polish
Create Date: 2026-12-16
"""

import json
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

from migrations.helpers import create_app_table_rls

revision: str = "0027_personal_sources"
down_revision: str | None = "0026_fresher_polish"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_SOURCES = (("naukri", "Naukri"), ("wellfound", "Wellfound"), ("unstop", "Unstop"))
PERSONAL = tuple(source for source, _ in NEW_SOURCES)
ATS = ("greenhouse", "lever", "ashby", "smartrecruiters", "workable")
CATEGORIES = ("big", "startup", "indian", "remote_first")
REGISTRY = Path(__file__).resolve().parents[1] / "data" / "0027_company_boards.json"
SWEEP_TASK = "listings.personal_sources_sweep"
SWEEP_ID = "0193a6c0-0000-7000-8000-000000000027"
PERSONAL_TASKS = (
    SWEEP_TASK,
    "listings.collect_naukri",
    "listings.collect_wellfound",
    "listings.collect_unstop",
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
        out.append({k: row[k] for k in ("ats", "slug", "company_name", "category")})
    return out


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    values = ", ".join(f"('{source}', '{label}', true)" for source, label in NEW_SOURCES)
    op.execute(
        f"INSERT INTO app.sources (id, label, enabled) VALUES {values} "
        "ON CONFLICT (id) DO NOTHING"
    )
    personal = ", ".join(f"'{source}'" for source in PERSONAL)
    op.execute(
        f"""
        CREATE TABLE app.personal_sources (
            owner_id uuid NOT NULL,
            source text NOT NULL,
            enabled boolean NOT NULL DEFAULT false,
            updated_at timestamptz NOT NULL DEFAULT now(),
            last_served_at timestamptz,
            CONSTRAINT personal_sources_pkey PRIMARY KEY (owner_id, source),
            CONSTRAINT personal_sources_owner_id_fkey FOREIGN KEY (owner_id)
                REFERENCES app.accounts (id) ON DELETE CASCADE,
            CONSTRAINT personal_sources_source_fkey FOREIGN KEY (source)
                REFERENCES app.sources (id) ON DELETE CASCADE,
            CONSTRAINT personal_sources_source_check CHECK (source IN ({personal}))
        )
        """
    )
    create_app_table_rls("personal_sources")
    # The sweep reads the Students who turned a Source on.
    op.execute(
        "CREATE INDEX personal_sources_enabled_idx ON app.personal_sources (source, updated_at) "
        "WHERE enabled"
    )
    op.execute(
        "ALTER TABLE app.provider_runs "
        "DROP CONSTRAINT provider_runs_purpose_check, "
        "ADD CONSTRAINT provider_runs_purpose_check "
        "CHECK (purpose IN ('jobs', 'naukri', 'wellfound'))"
    )
    op.execute("ALTER TABLE app.listings ADD COLUMN salary text")
    op.execute(
        "ALTER TABLE app.listings ADD CONSTRAINT listings_salary_check "
        "CHECK (char_length(salary) <= 120) NOT VALID"
    )
    op.execute("ALTER TABLE app.listings VALIDATE CONSTRAINT listings_salary_check")
    bind = op.get_bind()
    for row in _registry():
        bind.execute(
            sa.text(
                "INSERT INTO app.company_boards (ats, slug, company_name, category) "
                "VALUES (:ats, :slug, :company_name, :category) "
                "ON CONFLICT (ats, slug) DO NOTHING"
            ),
            row,
        )
    op.execute(
        f"""
        INSERT INTO app.schedules (id, kind, owner_id, next_run_at, "interval")
        VALUES ('{SWEEP_ID}', '{SWEEP_TASK}', NULL,
                now() + interval '2 hours', interval '1 hour')
        ON CONFLICT ON CONSTRAINT schedules_kind_owner_key DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    personal = ", ".join(f"'{source}'" for source in PERSONAL)
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.listings
                       WHERE source IN ({personal}) AND pin_count > 0) THEN
                RAISE EXCEPTION 'downgrade 0027: tracked Listings of personal sources exist';
            END IF;
        END
        $$
        """
    )
    tasks = ", ".join(f"'{task}'" for task in PERSONAL_TASKS)
    op.execute(f"DELETE FROM app.schedules WHERE kind = '{SWEEP_TASK}' AND owner_id IS NULL")
    op.execute(f"DELETE FROM app.job_outbox WHERE task IN ({tasks})")
    # Deferred jobs of these tasks would fail on the older code.
    op.execute(
        f"DELETE FROM app.procrastinate_jobs WHERE task_name IN ({tasks}) AND status = 'todo'"
    )
    # The seeded boards stay: an admin may have added or edited the same rows, and the
    # older code reads them as ordinary boards.
    op.execute("ALTER TABLE app.listings DROP CONSTRAINT IF EXISTS listings_salary_check")
    op.execute("ALTER TABLE app.listings DROP COLUMN IF EXISTS salary")
    op.execute(f"DELETE FROM app.provider_runs WHERE purpose IN ({personal})")
    op.execute(
        "ALTER TABLE app.provider_runs "
        "DROP CONSTRAINT provider_runs_purpose_check, "
        "ADD CONSTRAINT provider_runs_purpose_check CHECK (purpose IN ('jobs'))"
    )
    op.execute("DROP TABLE IF EXISTS app.personal_sources")
    op.execute(f"DELETE FROM app.source_passes WHERE source IN ({personal})")
    # Listings of these sources reference them (ON DELETE RESTRICT): remove them first.
    op.execute(f"DELETE FROM app.listings WHERE source IN ({personal})")
    op.execute(f"DELETE FROM app.sources WHERE id IN ({personal})")
