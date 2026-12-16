"""More than one Apify key per Student (spec-apify-key-pool).

* ``provider_credentials`` (RLS already forced) grows into a pool of at most 5 keys per owner:
  ``slot`` (1..5, the order and the limit), ``label`` (at most 40 characters), ``enabled``,
  ``status`` (``ok``, ``invalid``, ``exhausted``, ``not_permitted``, ``blocked``) with
  ``exhausted_until``, ``monthly_cap_usd`` (NULL: the Student's default cap), ``token_updated_at``
  (when the secret last changed). The existing key is key #1 (slot 1, label ``Main key``): its
  ciphertext and AAD are untouched. The unique constraint is recreated under the SAME name over
  ``(owner_id, provider, slot)``, so the previous release's upsert (slot defaults to 1) still
  replaces key #1 during a deploy overlap.
* A Student whose collection was paused (``provider_status``) has the pause copied onto key #1.
  The table stays: it is now the roll-up written only when no key is usable.
* ``provider_runs.key_id`` (nullable, ``ON DELETE SET NULL``, indexed): the key a run was started
  on. Backfilled to the owner's key #1 for every run of an owner with a key; a run of a removed
  key keeps its cost with ``key_id`` NULL. ``provider_runs.account_ref`` is the Apify account
  (``provider_user_id``) the key held when the run started (credit is per account: a key removed
  and added again keeps its account's spend); backfilled from key #1 the same way.

Nothing is scheduled or enqueued here. ``lock_timeout`` keeps a busy table from queueing the app
behind the migration.

Revision ID: 0029_apify_key_pool
Revises: 0028_refresh_incremental
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0029_apify_key_pool"
down_revision: str | None = "0028_refresh_incremental"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        """
        ALTER TABLE app.provider_credentials
            ADD COLUMN slot smallint NOT NULL DEFAULT 1,
            ADD COLUMN label text NOT NULL DEFAULT 'Main key',
            ADD COLUMN enabled boolean NOT NULL DEFAULT true,
            ADD COLUMN status text NOT NULL DEFAULT 'ok',
            ADD COLUMN exhausted_until timestamptz,
            ADD COLUMN monthly_cap_usd numeric(10, 4),
            ADD COLUMN token_updated_at timestamptz NOT NULL DEFAULT now()
        """
    )
    op.execute("UPDATE app.provider_credentials SET token_updated_at = updated_at")
    op.execute(
        """
        ALTER TABLE app.provider_credentials
            DROP CONSTRAINT provider_credentials_owner_provider_key,
            ADD CONSTRAINT provider_credentials_owner_provider_key
                UNIQUE (owner_id, provider, slot),
            ADD CONSTRAINT provider_credentials_slot_check CHECK (slot BETWEEN 1 AND 5),
            ADD CONSTRAINT provider_credentials_label_check
                CHECK (char_length(label) BETWEEN 1 AND 40),
            ADD CONSTRAINT provider_credentials_status_check
                CHECK (status IN ('ok', 'invalid', 'exhausted', 'not_permitted', 'blocked')),
            ADD CONSTRAINT provider_credentials_cap_check
                CHECK (monthly_cap_usd IS NULL OR monthly_cap_usd BETWEEN 0.25 AND 100)
        """
    )
    # A paused Student's pause moves onto key #1 (the only key they have).
    op.execute(
        """
        UPDATE app.provider_credentials c
        SET status = CASE s.reason
                WHEN 'key_invalid' THEN 'invalid'
                WHEN 'credit_exhausted' THEN 'exhausted'
                WHEN 'not_permitted' THEN 'not_permitted'
                WHEN 'account_blocked' THEN 'blocked'
                ELSE c.status END,
            exhausted_until = CASE WHEN s.reason = 'credit_exhausted' THEN s.exhausted_until END
        FROM app.provider_status s
        WHERE s.owner_id = c.owner_id AND s.status = 'paused'
        """
    )

    op.execute(
        """
        ALTER TABLE app.provider_runs
            ADD COLUMN key_id uuid,
            ADD COLUMN account_ref text,
            ADD CONSTRAINT provider_runs_key_id_fkey FOREIGN KEY (key_id)
                REFERENCES app.provider_credentials (id) ON DELETE SET NULL
        """
    )
    op.execute(
        "UPDATE app.provider_runs r SET key_id = c.id, account_ref = c.provider_user_id "
        "FROM app.provider_credentials c "
        "WHERE c.owner_id = r.owner_id AND c.slot = 1 AND c.provider = 'apify'"
    )
    op.execute(
        "CREATE INDEX provider_runs_key_idx ON app.provider_runs (key_id) "
        "WHERE key_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP INDEX IF EXISTS app.provider_runs_key_idx")
    op.execute(
        "ALTER TABLE app.provider_runs "
        "DROP CONSTRAINT IF EXISTS provider_runs_key_id_fkey, DROP COLUMN IF EXISTS key_id, "
        "DROP COLUMN IF EXISTS account_ref"
    )
    # The older code knows one key per Student and its pause in provider_status: carry the
    # primary key's failure over, then drop the other keys (their tokens are not recoverable
    # from anywhere else: the Student adds them again after a re-upgrade).
    op.execute(
        """
        INSERT INTO app.provider_status (owner_id, status, reason, exhausted_until)
        SELECT owner_id, 'paused',
               CASE status WHEN 'invalid' THEN 'key_invalid'
                           WHEN 'exhausted' THEN 'credit_exhausted'
                           WHEN 'not_permitted' THEN 'not_permitted'
                           ELSE 'account_blocked' END,
               CASE WHEN status = 'exhausted' THEN exhausted_until END
        FROM (
            SELECT DISTINCT ON (owner_id) owner_id, status, exhausted_until
            FROM app.provider_credentials ORDER BY owner_id, slot
        ) primary_key
        WHERE status <> 'ok'
        ON CONFLICT (owner_id) DO NOTHING
        """
    )
    op.execute(
        """
        DELETE FROM app.provider_credentials c
        USING (
            SELECT DISTINCT ON (owner_id) id AS keep_id, owner_id
            FROM app.provider_credentials ORDER BY owner_id, slot
        ) k
        WHERE c.owner_id = k.owner_id AND c.id <> k.keep_id
        """
    )
    op.execute(
        """
        ALTER TABLE app.provider_credentials
            DROP CONSTRAINT IF EXISTS provider_credentials_cap_check,
            DROP CONSTRAINT IF EXISTS provider_credentials_status_check,
            DROP CONSTRAINT IF EXISTS provider_credentials_label_check,
            DROP CONSTRAINT IF EXISTS provider_credentials_slot_check,
            DROP CONSTRAINT provider_credentials_owner_provider_key,
            ADD CONSTRAINT provider_credentials_owner_provider_key UNIQUE (owner_id, provider),
            DROP COLUMN IF EXISTS token_updated_at,
            DROP COLUMN IF EXISTS monthly_cap_usd,
            DROP COLUMN IF EXISTS exhausted_until,
            DROP COLUMN IF EXISTS status,
            DROP COLUMN IF EXISTS enabled,
            DROP COLUMN IF EXISTS label,
            DROP COLUMN IF EXISTS slot
        """
    )
