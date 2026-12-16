"""listings.tasks: job entry points (AD-4). Arguments are ids only.

* ``listings.collect`` (``owner_id``, optional ``day``): one collection run for a Student,
  scoped to their Preferences. Enqueued by the daily ``schedules`` row (``scheduler_tick``)
  and, on a saved Provider Key, as ``listings.collect:student:<owner>:<local_date>``. A run
  refused by the refresh gate (``in_progress`` / ``cooldown``) re-enqueues itself under that
  same key with ``day``, for when the gate opens.
* ``listings.poll_provider_run`` (``provider_run_id``): one poll of a running Apify run; it
  re-enqueues itself with backoff until the run ends. A transient Apify error raises, so the
  retry policy backs off; a failed actor run is never re-run. When the last retry fails the
  run is failed as ``poll_exhausted`` (``fail_exhausted_poll``).

* ``listings.reap_stale_runs`` (no ids; a global hourly ``schedules`` row from migration
  0013): fails runs stuck in ``starting`` or ``running`` (best-effort abort).

* Story 2.5, four daily global jobs (no ids; ``schedules`` rows from migration 0015, about
  03:00 UTC): ``listings.expire`` (past deadline, or unseen for enough runs), ``listings.purge``
  (deletes Listings expired longer than the grace period), ``listings.evict`` (trims the pool
  to its cap) and ``listings.quota_check`` (alerts near the database quota). A task that
  raises is retried by the jobs layer.

* Multi-source collection (spec-multi-source-collection), global ``schedules`` rows from
  migration 0022: ``listings.collect_boards`` (daily 00:30 UTC; optional ``pass_id`` and
  ``after_id`` cursor on the continuations it enqueues itself) and
  ``listings.collect_aggregators`` (every 12 h). Both run as the System.

* ``listings.levels_sweep`` (no ids; a global hourly ``schedules`` row from migration 0023,
  first due two hours after the migration): while a Listing has never been extracted
  (``levels_source`` NULL) and no backfill is active, enqueues ``listings.backfill_levels``.
* ``listings.backfill_levels`` (optional ``after_id`` cursor): the experience and batch
  backfill (spec-experience-and-batch-filter); it re-enqueues itself with the cursor until
  every unmarked Listing is read. When its last retry fails it records
  ``listings.levels_backfill_failed`` and the next sweep starts it again.

* spec-feed-quality, the same pattern: ``listings.quality_sweep`` (a global hourly
  ``schedules`` row from migration 0024, first due two hours after it) enqueues
  ``listings.backfill_quality`` (optional ``after_id`` cursor) while a Listing has never been
  refined (``quality_version`` NULL): the job type inferred from the title and a missing
  fingerprint filled in. A chain that fails records ``listings.quality_backfill_failed``.

* spec-personal-sources: ``listings.personal_sources_sweep`` (a global hourly ``schedules``
  row from migration 0027, first due two hours after it) enqueues, per Student who turned the
  Source on and is due, ``listings.collect_naukri`` / ``listings.collect_wellfound`` /
  ``listings.collect_indeed``
  (``owner_id``; key ``<task>:student:<owner>:<slot>``), and the shared
  ``listings.collect_unstop`` (``pass_id``; one per 12-hour slot).

* spec-refresh-incremental: ``listings.refresh_unstop`` (``owner_id``, ``provider_run_id``),
  enqueued by "Refresh now" for a Student with Unstop on: one read of Unstop's public search
  for that Student, tracked by a ``provider_runs`` row of purpose ``unstop``.

All are idempotent: the run's ``run_key`` and status make a repeat a no-op.
"""

import uuid

from app.core.jobs import RetryPolicy, task

COLLECT = "listings.collect"
POLL_PROVIDER_RUN = "listings.poll_provider_run"
REAP_STALE_RUNS = "listings.reap_stale_runs"
EXPIRE = "listings.expire"
PURGE = "listings.purge"
EVICT = "listings.evict"
QUOTA_CHECK = "listings.quota_check"
COLLECT_BOARDS = "listings.collect_boards"
COLLECT_AGGREGATORS = "listings.collect_aggregators"
BACKFILL_LEVELS = "listings.backfill_levels"
LEVELS_SWEEP = "listings.levels_sweep"
BACKFILL_QUALITY = "listings.backfill_quality"
QUALITY_SWEEP = "listings.quality_sweep"
PERSONAL_SOURCES_SWEEP = "listings.personal_sources_sweep"
COLLECT_NAUKRI = "listings.collect_naukri"
COLLECT_WELLFOUND = "listings.collect_wellfound"
COLLECT_INDEED = "listings.collect_indeed"
COLLECT_UNSTOP = "listings.collect_unstop"
REFRESH_UNSTOP = "listings.refresh_unstop"

# A poll that keeps hitting a transient Apify error must outlast the run's 3-hour window,
# or the run would stay ``running`` with nobody polling it: 8 runs with waits of 4**n
# seconds (4 s up to 4**7 s, about 6 hours in total).
POLL_RETRY = RetryPolicy(max_attempts=8, exponential_wait=4)


@task(COLLECT)
async def collect(*, owner_id: uuid.UUID, day: int | None = None) -> None:
    """``day`` (a ``date.toordinal()``) is set on a run deferred by the refresh gate, so it
    still collects for the day it was due."""
    # Imported here: service imports this module for the task names.
    from datetime import date

    from app.modules.listings import service

    await service.collect_for_owner(owner_id, date.fromordinal(day) if day else None)


async def _poll_exhausted(*, provider_run_id: uuid.UUID) -> None:
    from app.modules.listings import service

    await service.fail_exhausted_poll(provider_run_id)


# When the last retry fails, the run is failed as ``poll_exhausted`` (aborted, best effort)
# instead of staying ``running`` for hours until the reaper.
@task(POLL_PROVIDER_RUN, retry=POLL_RETRY, on_final_failure=_poll_exhausted)
async def poll_provider_run(*, provider_run_id: uuid.UUID) -> None:
    from app.modules.listings import service

    await service.poll_provider_run(provider_run_id)


@task(REAP_STALE_RUNS)
async def reap_stale_runs() -> None:
    from app.modules.listings import service

    await service.reap_stale_runs()


@task(EXPIRE)
async def expire() -> None:
    from app.modules.listings import service

    await service.expire_listings()


@task(PURGE)
async def purge() -> None:
    from app.modules.listings import service

    await service.purge_listings()


@task(EVICT)
async def evict() -> None:
    from app.modules.listings import service

    await service.evict_listings()


@task(QUOTA_CHECK)
async def quota_check() -> None:
    from app.modules.listings import service

    await service.check_quota()


# A board job that raises (a database error) is retried from the same cursor; a board's own
# HTTP failure never raises. Few retries: the next daily pass reads every board again.
COLLECT_RETRY = RetryPolicy(max_attempts=3, exponential_wait=8)


@task(COLLECT_BOARDS, retry=COLLECT_RETRY)
async def collect_boards(*, pass_id: uuid.UUID | None = None, after_id: int = 0) -> None:
    from app.modules.listings import collection

    await collection.collect_boards(pass_id=pass_id, after_id=after_id)


@task(COLLECT_AGGREGATORS, retry=RetryPolicy(max_attempts=2, exponential_wait=8))
async def collect_aggregators() -> None:
    from app.modules.listings import collection

    await collection.collect_aggregators()


async def _backfill_exhausted(*, after_id: uuid.UUID | None = None) -> None:
    from app.modules.listings import service

    await service.levels_backfill_failed(after_id=after_id)


@task(
    BACKFILL_LEVELS,
    retry=RetryPolicy(max_attempts=3, exponential_wait=8),
    on_final_failure=_backfill_exhausted,
)
async def backfill_levels(*, after_id: uuid.UUID | None = None) -> None:
    from app.modules.listings import service

    await service.backfill_levels(after=after_id)


@task(LEVELS_SWEEP)
async def levels_sweep() -> None:
    from app.modules.listings import service

    await service.sweep_levels()


async def _quality_exhausted(*, after_id: uuid.UUID | None = None) -> None:
    from app.modules.listings import service

    await service.quality_backfill_failed(after_id=after_id)


@task(
    BACKFILL_QUALITY,
    retry=RetryPolicy(max_attempts=3, exponential_wait=8),
    on_final_failure=_quality_exhausted,
)
async def backfill_quality(*, after_id: uuid.UUID | None = None) -> None:
    from app.modules.listings import service

    await service.backfill_quality(after=after_id)


@task(QUALITY_SWEEP)
async def quality_sweep() -> None:
    from app.modules.listings import service

    await service.sweep_quality()


@task(PERSONAL_SOURCES_SWEEP)
async def personal_sources_sweep() -> None:
    from app.modules.listings import personal

    await personal.sweep()


# A repeat (a retry, a second sweep) is a no-op: the run key holds one run per slot.
@task(COLLECT_NAUKRI)
async def collect_naukri(*, owner_id: uuid.UUID) -> None:
    from app.modules.listings import personal

    await personal.collect_for_owner(owner_id, "naukri")


@task(COLLECT_WELLFOUND)
async def collect_wellfound(*, owner_id: uuid.UUID) -> None:
    from app.modules.listings import personal

    await personal.collect_for_owner(owner_id, "wellfound")


@task(COLLECT_INDEED)
async def collect_indeed(*, owner_id: uuid.UUID) -> None:
    from app.modules.listings import personal

    await personal.collect_for_owner(owner_id, "indeed")


@task(COLLECT_UNSTOP, retry=RetryPolicy(max_attempts=2, exponential_wait=8))
async def collect_unstop(*, pass_id: uuid.UUID | None = None) -> None:
    from app.modules.listings import collection

    await collection.collect_unstop(pass_id=pass_id)


@task(REFRESH_UNSTOP)
async def refresh_unstop(*, owner_id: uuid.UUID, provider_run_id: uuid.UUID) -> None:
    from app.modules.listings import collection

    await collection.refresh_unstop_for_owner(owner_id, provider_run_id)
