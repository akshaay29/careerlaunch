"""The dashboard's Tracker summary: counts per Status and "Applied this week"
(GET /applications/summary)."""

from datetime import timedelta

import pytest
from httpx import AsyncClient

from app.core import clock
from tests.maintenance_fixtures import mdb  # noqa: F401 (fixture)
from tests.tracker_fixtures import (  # noqa: F401 (fixtures)
    APPLICATIONS,
    PROBLEM,
    Student,
    TrackerDb,
    move,
    other_student,
    save,
    student,
    tdb,
)

pytestmark = pytest.mark.usefixtures("clean_jobs")

SUMMARY = f"{APPLICATIONS}/summary"
ORDER = ["saved", "applied", "interview", "offer", "rejected", "withdrawn"]


async def _summary(client: AsyncClient, headers: dict[str, str]) -> dict:
    resp = await client.get(SUMMARY, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _counts(body: dict) -> dict[str, int]:
    return {c["status"]: c["count"] for c in body["counts"]}


async def _saved(client: AsyncClient, student: Student, tdb: TrackerDb, job: str) -> str:
    return (await save(client, student[1], tdb.add(job)))["id"]


def _applied_on(tdb: TrackerDb, application_id: str, days_ago: int) -> None:
    day = clock.local_day(None) - timedelta(days=days_ago)
    tdb.execute("UPDATE app.applications SET applied_on = %s WHERE id = %s", (day, application_id))


async def test_summary_needs_a_token(client: AsyncClient) -> None:
    resp = await client.get(SUMMARY)
    assert resp.status_code == 401
    assert resp.headers["content-type"].startswith(PROBLEM)


async def test_no_applications_gives_every_status_at_zero(
    client: AsyncClient, student: Student, tdb: TrackerDb
) -> None:
    body = await _summary(client, student[1])
    assert [c["status"] for c in body["counts"]] == ORDER
    assert all(c["count"] == 0 for c in body["counts"])
    assert body["total"] == 0
    assert body["applied_last_7_days"] == 0


async def test_counts_per_status_and_applied_this_week(
    client: AsyncClient, student: Student, tdb: TrackerDb
) -> None:
    await _saved(client, student, tdb, "s1")
    await _saved(client, student, tdb, "s2")
    applied = await _saved(client, student, tdb, "a1")
    assert (await move(client, student[1], applied, "applied")).status_code == 200
    interview = await _saved(client, student, tdb, "i1")
    assert (await move(client, student[1], interview, "applied")).status_code == 200
    assert (await move(client, student[1], interview, "interview")).status_code == 200
    _applied_on(tdb, interview, 10)  # outside the window
    withdrawn = await _saved(client, student, tdb, "w1")
    assert (await move(client, student[1], withdrawn, "applied")).status_code == 200
    assert (await move(client, student[1], withdrawn, "withdrawn")).status_code == 200
    _applied_on(tdb, withdrawn, 6)  # the window's first day

    body = await _summary(client, student[1])
    assert [c["status"] for c in body["counts"]] == ORDER
    assert _counts(body) == {
        "saved": 2,
        "applied": 1,
        "interview": 1,
        "offer": 0,
        "rejected": 0,
        "withdrawn": 1,
    }
    assert body["total"] == 5
    # The Applied one (today) and the Withdrawn one (6 days ago); not the Interview one.
    assert body["applied_last_7_days"] == 2


async def test_applied_window_ends_seven_days_back(
    client: AsyncClient, student: Student, tdb: TrackerDb
) -> None:
    application = await _saved(client, student, tdb, "x1")
    _applied_on(tdb, application, 7)
    assert (await _summary(client, student[1]))["applied_last_7_days"] == 0
    _applied_on(tdb, application, 0)
    assert (await _summary(client, student[1]))["applied_last_7_days"] == 1


async def test_applied_window_uses_the_students_time_zone(
    client: AsyncClient, student: Student, tdb: TrackerDb
) -> None:
    # Kiritimati (UTC+14) and Pago Pago (UTC-11) are a calendar day or two apart: a date
    # that is "today" for one is outside or inside the window for the other.
    tdb.set_timezone(student[0], "Pacific/Kiritimati")
    application = await _saved(client, student, tdb, "tz1")
    today = clock.local_day("Pacific/Kiritimati")
    tdb.execute(
        "UPDATE app.applications SET applied_on = %s WHERE id = %s",
        (today - timedelta(days=6), application),
    )
    assert (await _summary(client, student[1]))["applied_last_7_days"] == 1
    tdb.execute(
        "UPDATE app.preferences SET timezone = 'Pacific/Pago_Pago' WHERE owner_id = %s",
        (student[0],),
    )
    tdb.execute(
        "UPDATE app.applications SET applied_on = %s WHERE id = %s",
        (today, application),
    )
    # Kiritimati's today is in the future for Pago Pago: not counted.
    assert (await _summary(client, student[1]))["applied_last_7_days"] == 0


async def test_another_students_applications_are_not_counted(
    client: AsyncClient, student: Student, other_student: Student, tdb: TrackerDb
) -> None:
    applied = await _saved(client, student, tdb, "a-only")
    assert (await move(client, student[1], applied, "applied")).status_code == 200
    await _saved(client, student, tdb, "a-only-2")

    mine = await _summary(client, student[1])
    assert mine["total"] == 2  # positive control
    theirs = await _summary(client, other_student[1])
    assert theirs["total"] == 0
    assert all(c["count"] == 0 for c in theirs["counts"])
    assert theirs["applied_last_7_days"] == 0
