"""matching.tasks: job entry points (AD-4). Arguments are ids only.

* ``matching.recompute`` (``owner_id``, ``priority``): re-scores one Student's candidate set
  and stores the scores (Story 3.2). Enqueued only by ``matching.service.mark_stale``: on the
  ``priority`` queue (``priority`` 1, key ``matching.recompute:student:<owner_id>:priority``)
  for the Student's own edits, on ``default`` (``priority`` 0, key
  ``matching.recompute:student:<owner_id>``) for new Listings. ``priority``
  only tells a run that must go again which queue to use. Idempotent.
* ``matching.rescore_sweep`` (no ids; a global hourly ``schedules`` row from migration 0024,
  first due two hours after it): marks stale every Student with a stored score of an older
  Match Score algorithm, so a release that changes the formula re-scores everyone once from
  its own code (spec-feed-quality). A no-op once every score is current.
"""

import uuid

from app.core.jobs import task

RECOMPUTE = "matching.recompute"
RESCORE_SWEEP = "matching.rescore_sweep"


@task(RECOMPUTE)
async def recompute(*, owner_id: uuid.UUID, priority: int = 0) -> None:
    # Imported here: service imports this module for the task name.
    from app.modules.matching import service

    await service.recompute_for_owner(owner_id, priority=bool(priority))


@task(RESCORE_SWEEP)
async def rescore_sweep() -> None:
    from app.modules.matching import service

    await service.rescore_outdated()
