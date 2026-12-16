"""Only new jobs (spec-refresh-incremental), the pure half: Naukri's incremental input and
state key, Wellfound's window from the last succeeded run, the state salt, the per-source
manual cooldowns and the estimate. The DB half is ``test_refresh_incremental_db``."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.adapters.apify import personal_sources as ps
from app.modules.listings import personal
from app.ports.source_adapter import SourceQuery

OWNER = uuid.UUID("0193a6c0-1111-7000-8000-000000000001")
ON = datetime(2026, 12, 1, 9, tzinfo=UTC)
TODAY = date(2026, 12, 16)


def _naukri(**fields: object) -> dict:
    query = SourceQuery(
        role_titles=fields.pop("role_titles", ("Backend Developer",)),  # type: ignore[arg-type]
        locations=fields.pop("locations", ("Pune",)),  # type: ignore[arg-type]
        max_experience_years=fields.pop("max_experience_years", 1),  # type: ignore[arg-type]
        state_salt=fields.pop("state_salt", personal.state_salt(OWNER, ON, None)),  # type: ignore[arg-type]
        **fields,  # type: ignore[arg-type]
    )
    return ps.naukri_input(query)


# --------------------------------------------------------------------------- Naukri


def test_naukri_without_a_salt_is_not_incremental() -> None:
    built = ps.naukri_input(SourceQuery(role_titles=("SDE",)))
    assert "incremental" not in built and "stateKey" not in built


def test_naukri_incremental_input() -> None:
    built = _naukri()
    assert built["incremental"] is True
    assert built["stateKey"].startswith("cl-") and len(built["stateKey"]) == 35
    # Never lower the job limit to save money (the owner's explicit rule).
    assert built["maxResults"] == 100
    assert "emitUnchanged" not in built and "emitExpired" not in built


def test_the_state_key_is_stable_and_never_holds_an_id_or_a_title() -> None:
    first, again = _naukri(), _naukri()
    assert first["stateKey"] == again["stateKey"]
    for clear in (str(OWNER), OWNER.hex, "Backend", "Pune"):
        assert clear not in first["stateKey"]
    # Only the search and the salt matter, not the size or the format.
    assert _naukri(limit=40)["stateKey"] == first["stateKey"]


@pytest.mark.parametrize(
    "change",
    [
        {"role_titles": ("Data Analyst",)},
        {"role_titles": ("Backend Developer", "SDE")},
        {"locations": ("Bengaluru",)},
        {"locations": ()},
        {"max_experience_years": 3},
        {"state_salt": personal.state_salt(uuid.uuid4(), ON, None)},
    ],
)
def test_a_changed_search_or_student_is_a_new_state_key(change: dict) -> None:
    assert _naukri(**change)["stateKey"] != _naukri()["stateKey"]


def test_the_state_salt_changes_when_the_source_is_turned_on_again_or_a_run_is_lost() -> None:
    base = personal.state_salt(OWNER, ON, None)
    assert personal.state_salt(OWNER, ON, None) == base
    assert personal.state_salt(OWNER, ON + timedelta(days=3), None) != base
    assert personal.state_salt(OWNER, ON, uuid.uuid4()) != base
    assert personal.state_salt(OWNER, None, None) != base
    # The salt holds the Student's id, so it is only ever hashed into the key.
    assert str(OWNER) in base


def test_the_incremental_input_holds_no_credential_field() -> None:
    assert "session" not in json.dumps(_naukri()).lower().replace("stateKey", "")


# --------------------------------------------------------------------------- Wellfound


def test_wellfound_input_uses_the_given_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ps, "_utc_today", lambda: datetime(2026, 12, 16, 3, tzinfo=UTC))
    assert ps.wellfound_input(SourceQuery(role_titles=("SDE",)))["fromDate"] == "2026-12-02"
    built = ps.wellfound_input(SourceQuery(role_titles=("SDE",), since=date(2026, 12, 14)))
    assert built["fromDate"] == "2026-12-14"
    assert built["maxResults"] == 30  # never lowered


def _last(days_ago: float, **fields: object) -> personal.LastRun:
    started = datetime(2026, 12, 16, 3, tzinfo=UTC) - timedelta(days=days_ago)
    return personal.LastRun(started=started, title="backend developer", **fields)  # type: ignore[arg-type]


TITLE = "backend developer"


def test_no_earlier_run_is_the_fourteen_day_window() -> None:
    assert personal.wellfound_since(TODAY, None, TITLE) == date(2026, 12, 2)


def test_the_window_starts_a_day_before_the_last_succeeded_run() -> None:
    assert personal.wellfound_since(TODAY, _last(1), TITLE) == date(2026, 12, 14)
    assert personal.wellfound_since(TODAY, _last(0.05), TITLE) == date(2026, 12, 15)
    assert personal.wellfound_since(TODAY, _last(5), TITLE) == date(2026, 12, 10)


def test_a_last_run_older_than_the_window_falls_back_to_fourteen_days() -> None:
    assert personal.wellfound_since(TODAY, _last(14), TITLE) == date(2026, 12, 2)
    assert personal.wellfound_since(TODAY, _last(40), TITLE) == date(2026, 12, 2)


def test_another_role_title_is_a_new_search_with_the_full_window() -> None:
    assert personal.wellfound_since(TODAY, _last(1), "data analyst") == date(2026, 12, 2)


def test_a_limited_run_does_not_advance_the_window() -> None:
    limited = _last(
        1,
        hit_limit=True,
        window_from=date(2026, 12, 8),
        oldest_posted=datetime(2026, 12, 12, 5, tzinfo=UTC),
    )
    # The window restarts where the limited run's own did, not a day before it ended.
    assert personal.wellfound_since(TODAY, limited, TITLE) == date(2026, 12, 8)
    # ... never past the oldest posting it returned (if that is earlier) ...
    early = _last(1, hit_limit=True, oldest_posted=datetime(2026, 12, 6, tzinfo=UTC))
    assert personal.wellfound_since(TODAY, early, TITLE) == date(2026, 12, 6)
    # ... and never older than the fourteen-day window (the v1.0.14 behaviour at worst).
    old = _last(1, hit_limit=True, window_from=date(2026, 11, 20))
    assert personal.wellfound_since(TODAY, old, TITLE) == date(2026, 12, 2)
    # Without the flag the same run advances.
    assert personal.wellfound_since(TODAY, _last(1, window_from=date(2026, 12, 8)), TITLE) == date(
        2026, 12, 14
    )


def test_the_first_title_is_what_the_adapter_searches() -> None:
    assert personal.first_title(["  Backend   Developer ", "SDE"]) == "backend developer"
    assert personal.first_title(["", "  "]) == "software engineer"
    assert personal.first_title([]) == ps.WELLFOUND_DEFAULT_QUERY


# --------------------------------------------------------------------------- the specs


def test_manual_cooldowns_are_shorter_than_the_scheduled_ones() -> None:
    for source in ("naukri", "wellfound", "unstop"):
        spec = personal.spec(source)
        assert spec.manual_cooldown < spec.cooldown
    assert personal.spec("naukri").incremental and personal.spec("wellfound").incremental
    assert not personal.spec("unstop").incremental


def test_the_run_estimate_stays_the_worst_case_a_full_run() -> None:
    naukri, wellfound = personal.spec("naukri"), personal.spec("wellfound")
    assert naukri.estimated_run_usd == Decimal("0.0210")
    assert wellfound.estimated_run_usd == Decimal("0.0337")
    # The cap a run is started with never falls below its worst-case estimate.
    assert naukri.max_charge_usd >= naukri.estimated_run_usd
    assert wellfound.max_charge_usd >= wellfound.estimated_run_usd
    # The age rule is longer than the windows, so a live job is never expired early.
    assert personal.INCREMENTAL_POSTED_DAYS > ps.NAUKRI_FRESHNESS_DAYS
    assert personal.INCREMENTAL_POSTED_DAYS > personal.WELLFOUND_WINDOW.days
    assert personal.WELLFOUND_WINDOW.days == ps.WELLFOUND_WINDOW_DAYS
