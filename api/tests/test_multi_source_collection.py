"""Board and aggregator collection (spec-multi-source-collection) against the test database,
with an in-memory JobBoardClient: batching and the cursor chain, the time budget, auto-disable,
passes, kill switches, the aggregator job, cross-source dedupe, the expiry extension and the
migration's seed. One test (or more) per matching row of the spec's I/O matrix."""

import json
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.core.config import get_settings
from app.modules.listings import collection, service
from app.ports.job_board import BoardFetchError, BoardPage, install_job_board_client
from tests.conftest import alembic_config
from tests.fakes.job_board import FakeJobBoardClient, posting
from tests.listing_fixtures import draft
from tests.maintenance_fixtures import MaintenanceDb, mdb  # noqa: F401 (fixture)

pytestmark = pytest.mark.usefixtures("clean_jobs")

REGISTRY = (
    Path(__file__).resolve().parents[1] / "app/modules/listings/data/company_boards.json"
)
SEED_SNAPSHOT = Path(__file__).resolve().parents[1] / "migrations/data/0022_company_boards.json"
# 0027 seeds more boards (ON CONFLICT DO NOTHING): head holds both snapshots.
MORE_BOARDS = Path(__file__).resolve().parents[1] / "migrations/data/0027_company_boards.json"


def _reseed(db: MaintenanceDb) -> None:
    rows = json.loads(REGISTRY.read_text(encoding="utf-8"))
    db.execute("DELETE FROM app.company_boards")
    for row in rows:
        db.execute(
            "INSERT INTO app.company_boards (ats, slug, company_name, category) "
            "VALUES (%s, %s, %s, %s)",
            (row["ats"], row["slug"], row["company_name"], row["category"]),
        )


@pytest.fixture
def boards(mdb: MaintenanceDb) -> Iterator[MaintenanceDb]:  # noqa: F811
    """An empty board registry for the test; the seeded registry is restored after."""
    mdb.execute("DELETE FROM app.company_boards")
    yield mdb
    _reseed(mdb)


@pytest.fixture
def settings_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    """Set env vars for Settings; the cache is cleared before and after."""
    get_settings.cache_clear()
    yield monkeypatch
    monkeypatch.undo()
    get_settings.cache_clear()


def _set(env: pytest.MonkeyPatch, **values: object) -> None:
    for key, value in values.items():
        env.setenv(key.upper(), str(value))
    get_settings.cache_clear()


def add_board(
    db: MaintenanceDb,
    ats: str,
    slug: str,
    name: str | None = None,
    *,
    category: str = "startup",
    ok_days_ago: float | None = None,
) -> int:
    return db.execute(
        "INSERT INTO app.company_boards (ats, slug, company_name, category, last_ok_at) "
        "VALUES (%s, %s, %s, %s, CASE WHEN %s::float8 IS NULL THEN NULL "
        "ELSE now() - %s::float8 * interval '1 day' END) RETURNING id",
        (ats, slug, name or slug.title(), category, ok_days_ago, ok_days_ago),
    )[0][0]


def board_row(db: MaintenanceDb, board_id: int) -> tuple:
    return db.execute(
        "SELECT enabled, consecutive_failures, last_error, last_ok_at IS NOT NULL "
        "FROM app.company_boards WHERE id = %s",
        (board_id,),
    )[0]


def listings_by_source(db: MaintenanceDb) -> dict[str, list[str]]:
    rows = db.execute(
        "SELECT source, source_job_id FROM app.listings WHERE expired_at IS NULL ORDER BY 2"
    )
    out: dict[str, list[str]] = {}
    for source, job_id in rows:
        out.setdefault(source, []).append(job_id)
    return out


def outbox_keys(db: MaintenanceDb) -> list[str]:
    return [r[0] for r in db.execute("SELECT key FROM app.job_outbox ORDER BY key")]


def passes(db: MaintenanceDb) -> list[tuple]:
    return db.execute(
        "SELECT source, ok, failed, succeeded, finished_at IS NOT NULL "
        "FROM app.source_passes ORDER BY source"
    )


def install(fake: FakeJobBoardClient) -> Iterator[FakeJobBoardClient]:
    install_job_board_client(fake)
    try:
        yield fake
    finally:
        install_job_board_client(None)


# --------------------------------------------------------------------------- board pass


async def test_board_pass_chains_with_a_cursor_and_closes_the_pass(
    boards: MaintenanceDb, settings_env: pytest.MonkeyPatch
) -> None:
    _set(settings_env, board_batch_size=2, board_concurrency=2)
    ids = [add_board(boards, "greenhouse", f"co{n}") for n in range(5)]
    fake = FakeJobBoardClient(
        {
            ("greenhouse", "co0"): [
                posting("greenhouse", "co0:1", company="Co0"),
                posting("greenhouse", "co0:2", "Senior Backend Engineer", company="Co0"),
                posting("greenhouse", "co0:3", "Account Executive", company="Co0"),
                posting("greenhouse", "co0:4", location="San Francisco, CA", company="Co0"),
            ],
            ("greenhouse", "co3"): [
                posting("greenhouse", "co3:1", "Backend Developer", company="Co3",
                        location="Remote (Worldwide)", remote=True, needs_detail=True),
            ],
        }
    )
    for _ in install(fake):
        first = await collection.collect_boards()
        assert first is not None and first.continued and first.cursor == ids[1]
        keys = outbox_keys(boards)
        assert len(keys) == 1 and keys[0].startswith("listings.collect_boards:pass:")
        pass_id = uuid.UUID(keys[0].split(":")[2])
        assert keys[0].endswith(f":{ids[1]}")

        second = await collection.collect_boards(pass_id=pass_id, after_id=first.cursor)
        assert second is not None and second.continued and second.cursor == ids[3]
        third = await collection.collect_boards(pass_id=pass_id, after_id=second.cursor)
        assert third is not None and third.boards == 1 and not third.continued
        assert third.finished_pass
    assert fake.board_calls == [("greenhouse", f"co{n}") for n in range(5)]
    assert fake.closed == 3  # one client per job, always closed
    assert fake.described == ["co3:1"]  # the detail is fetched only for a kept posting
    assert listings_by_source(boards) == {"greenhouse": ["co0:1", "co3:1"]}
    assert passes(boards) == [("greenhouse", 5, 0, True, True)]

    runs = boards.ops("listings.boards_collected")
    assert [r["boards"] for r in runs] == [2, 2, 1]
    assert runs[0]["fetched"] == 4 and runs[0]["kept"] == 1
    assert (runs[0]["too_senior"], runs[0]["not_tech"], runs[0]["location"]) == (1, 1, 1)
    assert runs[1]["details"] == 1 and runs[1]["ingested"] == 1
    assert boards.ops("listings.board_pass_finished") == [
        {"sources": 1, "succeeded": 1, "boards_ok": 5, "boards_failed": 0,
         "boards_disabled": 0}
    ]
    assert pass_id == collection.scheduled_pass_id()  # the first job's pass is the day's
    # The System ingests into the shared pool, once per job with drafts.
    rows = boards.execute(
        "SELECT owner_id FROM app.ops_events WHERE kind = 'listings.ingested'"
    )
    assert rows == [(None,), (None,)]
    assert boards.execute(
        "SELECT count(*) FROM app.listings WHERE visibility_owner_id IS NOT NULL "
        "OR collected_by IS NOT NULL"
    ) == [(0,)]


async def test_a_job_stops_starting_boards_after_its_time_budget(
    boards: MaintenanceDb, settings_env: pytest.MonkeyPatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set(settings_env, board_batch_size=10, board_concurrency=1, board_job_budget_seconds=90)
    ids = [add_board(boards, "lever", f"lv{n}") for n in range(4)]

    class Clock:
        now = 0.0

        @classmethod
        def monotonic(cls) -> float:
            return cls.now

    class SlowFake(FakeJobBoardClient):
        async def list_board(self, board):  # noqa: ANN001, ANN202
            Clock.now += 45.0  # each board read takes 45 s of the 90 s budget
            return await super().list_board(board)

    monkeypatch.setattr(collection, "time", Clock)
    fake = SlowFake()
    for _ in install(fake):
        result = await collection.collect_boards()
    assert result is not None
    # Two boards were started inside the budget; the third check (at 90 s) was over it.
    assert fake.board_calls == [("lever", "lv0"), ("lever", "lv1")]
    assert result.continued and result.cursor == ids[1]
    assert outbox_keys(boards)[0].endswith(f":{ids[1]}")


async def test_a_board_is_disabled_after_consecutive_failures_and_ok_resets(
    boards: MaintenanceDb, settings_env: pytest.MonkeyPatch
) -> None:
    _set(settings_env, board_disable_after_failures=3)
    bad = add_board(boards, "ashby", "gone")
    flaky = add_board(boards, "ashby", "flaky")
    add_board(boards, "ashby", "fine1")
    add_board(boards, "ashby", "fine2")
    fake = FakeJobBoardClient(
        {("ashby", "gone"): BoardFetchError("http_404"),
         ("ashby", "flaky"): BoardFetchError("timeout")}
    )
    for _ in install(fake):
        await collection.collect_boards(pass_id=uuid.uuid4())
        await collection.collect_boards(pass_id=uuid.uuid4())
        assert board_row(boards, bad) == (True, 2, "http_404", False)
        # A timeout (transient) is recorded but never counted toward disable.
        assert board_row(boards, flaky) == (True, 0, "timeout", False)
        fake.boards[("ashby", "flaky")] = []
        await collection.collect_boards(pass_id=uuid.uuid4())
    assert board_row(boards, bad) == (False, 3, "http_404", False)
    assert board_row(boards, flaky) == (True, 0, None, True)
    assert boards.ops("listings.boards_collected")[-1]["boards_disabled"] == 1
    assert boards.ops("listings.board_pass_finished")[-1]["boards_disabled"] == 1
    fake.board_calls.clear()
    for _ in install(fake):
        await collection.collect_boards(pass_id=uuid.uuid4())
    assert ("ashby", "gone") not in fake.board_calls  # a disabled board is not read


async def test_an_outage_of_the_whole_source_does_not_count_toward_disable(
    boards: MaintenanceDb, settings_env: pytest.MonkeyPatch
) -> None:
    _set(settings_env, board_disable_after_failures=1)
    ids = [add_board(boards, "lever", f"down{n}") for n in range(2)]
    fake = FakeJobBoardClient({("lever", f"down{n}"): BoardFetchError("http_5xx")
                               for n in range(2)})
    for _ in install(fake):
        await collection.collect_boards(pass_id=uuid.uuid4())
    # failed > ok: the pass failed, so this pass's failures are taken back.
    assert [board_row(boards, i)[:2] for i in ids] == [(True, 0), (True, 0)]
    assert passes(boards) == [("lever", 0, 2, False, True)]


async def test_a_repeated_job_counts_nothing_twice(
    boards: MaintenanceDb, settings_env: pytest.MonkeyPatch
) -> None:
    _set(settings_env, board_batch_size=2, board_concurrency=2)
    add_board(boards, "greenhouse", "a")
    bad = add_board(boards, "greenhouse", "b")
    add_board(boards, "greenhouse", "c")
    fake = FakeJobBoardClient({("greenhouse", "b"): BoardFetchError("http_404")})
    pass_id = uuid.uuid4()
    for _ in install(fake):
        first = await collection.collect_boards(pass_id=pass_id, after_id=0)
        snapshot = (passes(boards), board_row(boards, bad))
        again = await collection.collect_boards(pass_id=pass_id, after_id=0)
    assert first is not None and again is not None and first.cursor == again.cursor
    assert snapshot == ([("greenhouse", 1, 1, None, False)], (True, 1, "http_404", False))
    assert (passes(boards), board_row(boards, bad)) == snapshot
    # The continuation is queued once (the key is the queueing lock).
    assert len(set(outbox_keys(boards))) == 1


async def test_a_slow_board_times_out_and_the_job_stays_in_budget(
    boards: MaintenanceDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(collection, "BOARD_READ_TIMEOUT_SECONDS", 0.3)
    monkeypatch.setattr(collection, "DETAIL_MARGIN_SECONDS", 0.1)
    slow = add_board(boards, "workable", "slow")
    add_board(boards, "workable", "quick")
    fake = FakeJobBoardClient(
        {("workable", "quick"): [posting("workable", "quick:1", company="Quick")]},
        delays={("workable", "slow"): 30.0},
    )
    started = time.monotonic()
    for _ in install(fake):
        result = await collection.collect_boards(pass_id=uuid.uuid4())
    assert time.monotonic() - started < 10
    assert result is not None and (result.ok, result.failed) == (1, 1)
    assert board_row(boards, slow) == (True, 0, "timeout", False)
    assert listings_by_source(boards) == {"workable": ["quick:1"]}


async def test_an_adapter_crash_is_a_bad_payload(boards: MaintenanceDb) -> None:
    broken = add_board(boards, "lever", "broken")
    add_board(boards, "lever", "fine")
    fake = FakeJobBoardClient({("lever", "broken"): RuntimeError("adapter bug")})
    for _ in install(fake):
        result = await collection.collect_boards(pass_id=uuid.uuid4())
    assert result is not None and (result.ok, result.failed) == (1, 1)
    assert board_row(boards, broken) == (True, 1, "bad_payload", False)


async def test_a_page_capped_board_is_read_but_not_marked_complete(
    boards: MaintenanceDb,
) -> None:
    capped = add_board(boards, "smartrecruiters", "big")
    fake = FakeJobBoardClient({
        ("smartrecruiters", "big"): BoardPage(
            [posting("smartrecruiters", "big:1", company="Big")], complete=False
        ),
    })
    for _ in install(fake):
        await collection.collect_boards(pass_id=uuid.uuid4())
    # Read ok (failures reset) but last_ok_at stays unset: its Listings cannot expire unseen.
    assert board_row(boards, capped) == (True, 0, None, False)
    assert listings_by_source(boards) == {"smartrecruiters": ["big:1"]}


async def test_an_indian_board_keeps_a_blank_location(boards: MaintenanceDb) -> None:
    add_board(boards, "lever", "desi", category="indian")
    add_board(boards, "lever", "abroad")
    fake = FakeJobBoardClient({
        ("lever", "desi"): [posting("lever", "desi:1", location="", company="Desi")],
        ("lever", "abroad"): [posting("lever", "abroad:1", location="", company="Abroad")],
    })
    for _ in install(fake):
        await collection.collect_boards(pass_id=uuid.uuid4())
    assert listings_by_source(boards) == {"lever": ["desi:1"]}


async def test_a_mostly_failing_source_pass_is_not_succeeded(
    boards: MaintenanceDb,
) -> None:
    for n in range(3):
        add_board(boards, "greenhouse", f"down{n}")
    add_board(boards, "greenhouse", "up")
    add_board(boards, "lever", "fine")
    fake = FakeJobBoardClient({
        ("greenhouse", f"down{n}"): BoardFetchError("network") for n in range(3)
    })
    for _ in install(fake):
        await collection.collect_boards()
    assert passes(boards) == [
        ("greenhouse", 1, 3, False, True),
        ("lever", 1, 0, True, True),
    ]


async def test_kill_switch_and_disabled_sources(
    boards: MaintenanceDb, settings_env: pytest.MonkeyPatch
) -> None:
    add_board(boards, "lever", "a")
    add_board(boards, "ashby", "b")
    fake = FakeJobBoardClient()
    _set(settings_env, board_collection_enabled="false", aggregator_collection_enabled="false")
    for _ in install(fake):
        assert await collection.collect_boards() is None
        assert await collection.collect_aggregators() is None
    assert fake.board_calls == [] and fake.aggregator_calls == []
    assert boards.ops("listings.collect_skipped") == [{"disabled": 1}, {"disabled": 1}]

    _set(settings_env, board_collection_enabled="true")
    boards.execute("UPDATE app.sources SET enabled = false WHERE id = 'lever'")
    for _ in install(fake):
        await collection.collect_boards()
    assert fake.board_calls == [("ashby", "b")]

    boards.execute("UPDATE app.sources SET enabled = false WHERE id = ANY(%s)",
                   (["greenhouse", "ashby", "smartrecruiters", "workable"],))
    open_pass = uuid.uuid4()
    boards.execute(
        "INSERT INTO app.source_passes (id, pass_id, source, ok) VALUES (%s, %s, 'lever', 1)",
        (uuid.uuid4(), open_pass),
    )
    for _ in install(fake):
        assert await collection.collect_boards(pass_id=open_pass, after_id=5) is None
    assert boards.ops("listings.collect_skipped")[-1] == {"source_disabled": 1}
    # A continuation that finds collection off still closes its pass.
    assert boards.execute(
        "SELECT finished_at IS NOT NULL, succeeded FROM app.source_passes WHERE pass_id = %s",
        (open_pass,),
    ) == [(True, True)]


# --------------------------------------------------------------------------- aggregators


async def test_aggregators_collect_each_once_and_a_failure_is_isolated(
    boards: MaintenanceDb,
) -> None:
    boards.execute("UPDATE app.sources SET enabled = false WHERE id = 'jobicy'")
    fake = FakeJobBoardClient(
        aggregators={
            "remoteok": BoardFetchError("rate_limited"),
            "himalayas": [
                posting("himalayas", "acme/jobs/sde", "Software Engineer",
                        company="Acme Remote", location="Remote (India)", remote=True),
                posting("himalayas", "acme/jobs/ae", "Account Executive",
                        location="Remote (India)", remote=True),
                posting("himalayas", "acme/jobs/us", "Backend Engineer",
                        location="Remote (United States)", remote=True),
            ],
        }
    )
    for _ in install(fake):
        results = await collection.collect_aggregators()
    assert fake.aggregator_calls == ["himalayas", "remoteok"]  # jobicy is disabled
    assert results is not None
    assert [(r.source, r.ok, r.fetched, r.kept) for r in results] == [
        ("himalayas", True, 3, 1),
        ("remoteok", False, 0, 0),
    ]
    assert listings_by_source(boards) == {"himalayas": ["acme/jobs/sde"]}
    assert passes(boards) == [
        ("himalayas", 1, 0, True, True),
        ("remoteok", 0, 1, False, True),
    ]
    counts = boards.ops("listings.aggregators_collected")
    assert counts[0]["not_tech"] == 1 and counts[0]["location"] == 1
    assert counts[0]["ingested"] == 1 and counts[1]["ok"] == 0

    # A rerun within 11.5 h (a retried job) reads nothing again.
    fake.aggregator_calls.clear()
    for _ in install(fake):
        assert await collection.collect_aggregators() == []
    assert fake.aggregator_calls == []


async def test_an_aggregator_whose_ingest_crashes_does_not_stop_the_others(
    boards: MaintenanceDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    boards.execute("UPDATE app.sources SET enabled = false WHERE id = 'jobicy'")
    real = collection._collect_aggregator

    async def flaky(client, source, pass_id):  # noqa: ANN001, ANN202
        if source == "himalayas":
            raise RuntimeError("database refused")
        return await real(client, source, pass_id)

    monkeypatch.setattr(collection, "_collect_aggregator", flaky)
    fake = FakeJobBoardClient(aggregators={"remoteok": []})
    for _ in install(fake):
        results = await collection.collect_aggregators()
    assert results is not None
    assert [(r.source, r.ok) for r in results] == [("himalayas", False), ("remoteok", True)]
    # The pass is closed even so.
    assert boards.execute(
        "SELECT count(*) FROM app.source_passes WHERE finished_at IS NULL"
    ) == [(0,)]


# --------------------------------------------------------------------------- dedupe


@pytest.fixture
def sessions(engine: AsyncEngine) -> async_sessionmaker:
    return async_sessionmaker(engine, expire_on_commit=False)


async def _ingest(sessions: async_sessionmaker, *drafts) -> service.IngestCounts:
    async with sessions() as session:
        counts = await service.ingest_drafts(session, list(drafts), collected_by=None)
        await session.commit()
    return counts


def _same_job(source: str, job_id: str, **overrides: object):
    values = {
        "source": source,
        "source_job_id": job_id,
        "url": f"https://{source}.example.test/{job_id}",
        "title": "Software Engineer, Intern",
        "company_raw": "Stripe, Inc.",
        "location_raw": "Bengaluru, Karnataka, India",
    }
    values.update(overrides)
    return draft(1, **values)


async def test_ats_copy_supersedes_linkedin_and_later_copies_are_duplicates(
    mdb: MaintenanceDb, sessions: async_sessionmaker  # noqa: F811
) -> None:
    await _ingest(sessions, _same_job("linkedin", "li-1", company_raw="Stripe"))
    counts = await _ingest(sessions, _same_job("greenhouse", "stripe:1",
                                               location_raw="Bengaluru"))
    assert counts.created == 1 and counts.duplicates == 0
    assert listings_by_source(mdb) == {"greenhouse": ["stripe:1"]}  # LinkedIn superseded
    ats_id = mdb.execute("SELECT id FROM app.listings WHERE source = 'greenhouse'")[0][0]
    before = mdb.execute("SELECT last_seen_at FROM app.listings WHERE id = %s", (ats_id,))

    # LinkedIn re-collects it: a duplicate; LinkedIn stays expired, and the ATS copy is NOT
    # kept alive by it (only its own board keeps it seen).
    again = await _ingest(sessions, _same_job("linkedin", "li-1", company_raw="Stripe"))
    assert (again.duplicates, again.created, again.listings) == (1, 0, 1)
    assert listings_by_source(mdb) == {"greenhouse": ["stripe:1"]}
    after = mdb.execute("SELECT last_seen_at FROM app.listings WHERE id = %s", (ats_id,))
    assert after == before
    # An aggregator copy is a duplicate too.
    agg = await _ingest(sessions, _same_job("himalayas", "stripe/jobs/x"))
    assert agg.duplicates == 1 and listings_by_source(mdb) == {"greenhouse": ["stripe:1"]}
    assert mdb.ops("listings.ingested")[-1] == {
        "listings": 1, "created": 0, "rejected": 0, "duplicates": 1,
    }


async def test_dedupe_keeps_pins_manual_and_different_jobs(
    mdb: MaintenanceDb, sessions: async_sessionmaker  # noqa: F811
) -> None:
    await _ingest(sessions, _same_job("himalayas", "h-1"))
    mdb.execute("UPDATE app.listings SET pin_count = 1 WHERE source = 'himalayas'")
    await _ingest(sessions, _same_job("lever", "stripe:9"))
    # A pinned (tracked) copy is never superseded.
    assert listings_by_source(mdb) == {"himalayas": ["h-1"], "lever": ["stripe:9"]}
    # Different title or location bucket: a different job, no merge.
    counts = await _ingest(
        sessions,
        _same_job("linkedin", "li-2", title="Software Engineer II"),
        _same_job("linkedin", "li-3", location_raw="Remote"),
    )
    assert counts.created == 2 and counts.duplicates == 0
    # The same source never dedupes by fingerprint (only by its own job id).
    same = await _ingest(sessions, _same_job("lever", "stripe:10"))
    assert same.created == 1

    # The pinned lower copy re-collected: still upserted, so its last_seen_at moves, and it
    # never supersedes the higher copy.
    seen = mdb.execute("SELECT last_seen_at FROM app.listings WHERE source = 'himalayas'")
    again = await _ingest(sessions, _same_job("himalayas", "h-1"))
    assert again.duplicates == 0
    assert mdb.execute(
        "SELECT last_seen_at FROM app.listings WHERE source = 'himalayas'"
    )[0][0] > seen[0][0]
    assert "lever" in listings_by_source(mdb)


async def test_a_pre_fingerprint_linkedin_row_leaves_when_its_draft_is_a_duplicate(
    mdb: MaintenanceDb, sessions: async_sessionmaker  # noqa: F811
) -> None:
    await _ingest(sessions, _same_job("linkedin", "li-7", company_raw="Stripe"))
    # Stored before 0022: no fingerprint, so the ATS copy cannot find it.
    mdb.execute("UPDATE app.listings SET fingerprint = NULL WHERE source = 'linkedin'")
    await _ingest(sessions, _same_job("greenhouse", "stripe:7", location_raw="Bengaluru"))
    assert listings_by_source(mdb) == {"greenhouse": ["stripe:7"], "linkedin": ["li-7"]}
    # LinkedIn re-collects it: the draft is a duplicate and its own old row leaves the pool.
    again = await _ingest(sessions, _same_job("linkedin", "li-7", company_raw="Stripe"))
    assert again.duplicates == 1
    assert listings_by_source(mdb) == {"greenhouse": ["stripe:7"]}


# --------------------------------------------------------------------------- expiry


def _pass(db: MaintenanceDb, source: str, *, hours_ago: float, succeeded: bool) -> None:
    db.execute(
        "INSERT INTO app.source_passes (id, pass_id, source, started_at, finished_at, ok, "
        "failed, succeeded) VALUES (%s, %s, %s, now() - %s::float8 * interval '1 hour', "
        "now() - %s::float8 * interval '1 hour', 1, 0, %s)",
        (uuid.uuid7(), uuid.uuid7(), source, hours_ago, hours_ago - 0.5, succeeded),
    )


async def test_board_listings_expire_unseen_only_after_succeeded_passes(
    boards: MaintenanceDb,
) -> None:
    mdb = boards
    add_board(mdb, "greenhouse", "gh", ok_days_ago=0.1)
    add_board(mdb, "lever", "lv", ok_days_ago=0.1)
    old = mdb.add("gh:old", source="greenhouse", seen_days_ago=10)
    fresh = mdb.add("gh:fresh", source="greenhouse", seen_days_ago=0.01)
    lever_old = mdb.add("lv:old", source="lever", seen_days_ago=10)
    agg_old = mdb.add("hm:old", source="himalayas", seen_days_ago=10)
    # Greenhouse: two succeeded passes since. Lever: only failed passes.
    _pass(mdb, "greenhouse", hours_ago=30, succeeded=True)
    _pass(mdb, "greenhouse", hours_ago=6, succeeded=True)
    _pass(mdb, "lever", hours_ago=30, succeeded=False)
    _pass(mdb, "lever", hours_ago=6, succeeded=False)
    # Himalayas (an aggregator) needs LISTING_UNSEEN_RUNS (3) passes and 14 days.
    _pass(mdb, "himalayas", hours_ago=30, succeeded=True)
    _pass(mdb, "himalayas", hours_ago=6, succeeded=True)

    assert await service.expire_listings() == 1
    assert mdb.expired(old)
    assert not mdb.expired(fresh) and not mdb.expired(lever_old) and not mdb.expired(agg_old)
    assert mdb.ops("listings.expired") == [{"deadline": 0, "unseen": 1}]


async def test_board_expiry_needs_a_recent_pass_and_spares_pins(
    boards: MaintenanceDb,
) -> None:
    mdb = boards
    add_board(mdb, "ashby", "ash", ok_days_ago=0.1)
    add_board(mdb, "smartrecruiters", "sr", ok_days_ago=0.1)
    stale_passes = mdb.add("ash:1", source="ashby", seen_days_ago=30)
    pinned = mdb.add("sr:1", source="smartrecruiters", seen_days_ago=30, pins=1)
    # Ashby's 2nd most recent succeeded pass is older than the 4-day window.
    _pass(mdb, "ashby", hours_ago=24 * 10, succeeded=True)
    _pass(mdb, "ashby", hours_ago=6, succeeded=True)
    _pass(mdb, "smartrecruiters", hours_ago=30, succeeded=True)
    _pass(mdb, "smartrecruiters", hours_ago=6, succeeded=True)
    assert await service.expire_listings() == 0
    assert not mdb.expired(stale_passes) and not mdb.expired(pinned)


async def test_aggregator_listing_expires_after_three_passes_and_fifteen_days(
    mdb: MaintenanceDb,  # noqa: F811
) -> None:
    gone = mdb.add("jb:gone", source="jobicy", seen_days_ago=15)
    for hours in (30, 18, 6):
        _pass(mdb, "jobicy", hours_ago=hours, succeeded=True)
    assert await service.expire_listings() == 1
    assert mdb.expired(gone)


async def test_a_recent_board_listing_does_not_expire(boards: MaintenanceDb) -> None:
    add_board(boards, "greenhouse", "gh", ok_days_ago=0.1)
    recent = boards.add("gh:recent", source="greenhouse", seen_days_ago=2)
    _pass(boards, "greenhouse", hours_ago=30, succeeded=True)
    _pass(boards, "greenhouse", hours_ago=6, succeeded=True)
    assert await service.expire_listings() == 0
    assert not boards.expired(recent)


async def test_succeeded_then_failed_passes_expire_nothing(boards: MaintenanceDb) -> None:
    add_board(boards, "lever", "lv", ok_days_ago=3)
    old = boards.add("lv:old", source="lever", seen_days_ago=10)
    _pass(boards, "lever", hours_ago=80, succeeded=True)
    _pass(boards, "lever", hours_ago=30, succeeded=False)
    _pass(boards, "lever", hours_ago=6, succeeded=False)
    assert await service.expire_listings() == 0
    assert not boards.expired(old)


async def test_a_failing_board_keeps_its_listings_while_its_source_succeeds(
    boards: MaintenanceDb,
) -> None:
    add_board(boards, "greenhouse", "down", ok_days_ago=10)  # failing for 10 days
    add_board(boards, "greenhouse", "up", ok_days_ago=0.1)
    on_down = boards.add("down:1", source="greenhouse", seen_days_ago=10)
    on_up = boards.add("up:1", source="greenhouse", seen_days_ago=10)
    _pass(boards, "greenhouse", hours_ago=30, succeeded=True)
    _pass(boards, "greenhouse", hours_ago=6, succeeded=True)
    assert await service.expire_listings() == 1
    assert boards.expired(on_up) and not boards.expired(on_down)


async def test_purge_deletes_old_passes(mdb: MaintenanceDb) -> None:  # noqa: F811
    _pass(mdb, "greenhouse", hours_ago=24 * 100, succeeded=True)
    _pass(mdb, "greenhouse", hours_ago=1, succeeded=True)
    await service.purge_listings()
    assert len(passes(mdb)) == 1
    assert mdb.ops("listings.purged")[-1] == {"purged": 0, "passes": 1}


# --------------------------------------------------------------------------- migration


def test_migration_seeds_sources_registry_and_schedules(mdb: MaintenanceDb) -> None:  # noqa: F811
    cfg = alembic_config()
    command.downgrade(cfg, "0021_retention")
    try:
        assert mdb.execute("SELECT to_regclass('app.company_boards')") == [(None,)]
    finally:
        command.upgrade(cfg, "head")
    registry = json.loads(SEED_SNAPSHOT.read_text(encoding="utf-8"))
    assert len(registry) >= 400
    more = json.loads(MORE_BOARDS.read_text(encoding="utf-8"))
    seeded = {(r["ats"], r["slug"]) for r in registry} | {(r["ats"], r["slug"]) for r in more}
    assert mdb.execute("SELECT count(*) FROM app.company_boards WHERE enabled") == [
        (len(seeded),)
    ]
    labels = dict(mdb.execute("SELECT id, label FROM app.sources"))
    assert labels["greenhouse"] == "Greenhouse" and labels["remoteok"] == "Remote OK"
    assert {"lever", "ashby", "smartrecruiters", "workable", "himalayas", "jobicy"} <= set(labels)
    assert "remotive" not in labels and "arbeitnow" not in labels
    schedules = dict(
        mdb.execute(
            "SELECT kind, \"interval\" FROM app.schedules WHERE owner_id IS NULL "
            "AND kind LIKE 'listings.collect_%%'"
        )
    )
    assert set(schedules) == {"listings.collect_boards", "listings.collect_aggregators"}
    assert schedules["listings.collect_boards"].total_seconds() == 24 * 3600
    assert schedules["listings.collect_aggregators"].total_seconds() == 12 * 3600
    by_category = dict(
        mdb.execute("SELECT category, count(*) FROM app.company_boards GROUP BY 1")
    )
    assert set(by_category) == {"big", "startup", "indian", "remote_first"}


def test_migration_downgrade_refuses_while_new_source_listings_are_pinned(
    mdb: MaintenanceDb,  # noqa: F811
) -> None:
    mdb.add("gh:pinned", source="greenhouse", pins=1)
    cfg = alembic_config()
    try:
        # One transaction per migration: step down to 0022 first, so the refusal is the only
        # step that runs (and rolls back) below.
        command.downgrade(cfg, "0022_multi_source")
        with pytest.raises(Exception, match="pinned or tracked"):
            command.downgrade(cfg, "0021_retention")
        assert mdb.execute("SELECT to_regclass('app.company_boards')") != [(None,)]
    finally:
        command.upgrade(cfg, "head")


def test_migration_schedules_are_never_already_due(mdb: MaintenanceDb) -> None:  # noqa: F811
    # A 12 h schedule migrated late in the UTC day must not be due at once (00:45 + 12 h
    # can already be past).
    assert mdb.execute(
        "SELECT count(*) FROM app.schedules WHERE owner_id IS NULL "
        "AND kind LIKE 'listings.collect_%%' AND next_run_at <= now()"
    ) == [(0,)]
