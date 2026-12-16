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
        {"role_titles": ("SDE", "Backend Developer")},  # the order is part of the search
        {"locations": ("Bengaluru",)},
        {"locations": ()},
        {"max_experience_years": 3},
        # The actor cannot filter by job type: jobs of a type the Student did not want were
        # emitted (marked seen) and dropped, so widening the preference starts a fresh state.
        {"job_types": ("internship",)},
        {"state_salt": personal.state_salt(uuid.uuid4(), ON, None)},
    ],
)
def test_a_changed_search_or_student_is_a_new_state_key(change: dict) -> None:
    assert _naukri(**change)["stateKey"] != _naukri()["stateKey"]


def test_the_state_key_ignores_case_and_spacing_only() -> None:
    base = _naukri()["stateKey"]
    assert _naukri(role_titles=("backend developer",))["stateKey"] == base
    assert _naukri(role_titles=("  BACKEND   Developer ",))["stateKey"] == base
    assert _naukri(locations=("PUNE",))["stateKey"] == base
    assert _naukri(locations=(" pune, Maharashtra",))["stateKey"] == base
    # ... and the order of the job types, which is not a different preference.
    both = _naukri(job_types=("internship", "full_time"))["stateKey"]
    assert _naukri(job_types=("full_time", "internship"))["stateKey"] == both
    assert both != base


def test_the_state_salt_changes_when_the_source_is_turned_on_again_or_a_run_is_lost() -> None:
    base = personal.state_salt(OWNER, ON, None)
    assert personal.state_salt(OWNER, ON, None) == base
    assert personal.state_salt(OWNER, ON + timedelta(days=3), None) != base
    assert personal.state_salt(OWNER, ON, uuid.uuid4()) != base
    assert personal.state_salt(OWNER, None, None) != base
    # The salt holds the Student's id, so it is only ever hashed into the key.
    assert str(OWNER) in base


def test_the_incremental_inputs_hold_no_credential_field() -> None:
    from app.adapters.apify.linkedin_source import check_no_credentials

    naukri = _naukri()
    wellfound = ps.wellfound_input(
        SourceQuery(role_titles=("SDE",), state_salt="salt", since=date(2026, 12, 2))
    )
    for built in (naukri, wellfound):
        check_no_credentials(built)  # the state key and flags are not credential-like
        assert built["stateKey"].startswith("cl-")
        # The guard is live: a cookie or session field would be refused.
        for bad in ("cookie", "sessionId", "password"):
            with pytest.raises(ValueError):
                check_no_credentials({**built, bad: "x"})


# --------------------------------------------------------------------------- Wellfound


def test_wellfound_input_uses_the_given_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ps, "_utc_today", lambda: datetime(2026, 12, 16, 3, tzinfo=UTC))
    assert ps.wellfound_input(SourceQuery(role_titles=("SDE",)))["fromDate"] == "2026-12-02"
    built = ps.wellfound_input(SourceQuery(role_titles=("SDE",), since=date(2026, 12, 14)))
    assert built["fromDate"] == "2026-12-14"
    assert built["maxResults"] == 30  # never lowered


TITLE = "backend developer"


def _last(window_from: date | None, title: str = TITLE) -> personal.LastRun:
    return personal.LastRun(title=title, window_from=window_from)


def test_no_earlier_run_is_the_fourteen_day_window() -> None:
    assert personal.wellfound_since(TODAY, None, TITLE) == date(2026, 12, 2)


def test_the_window_is_held_still_while_the_state_lives() -> None:
    # The date is part of the state key, so it does not move with the runs: what is new is
    # the state's to say.
    assert personal.wellfound_since(TODAY, _last(date(2026, 12, 2)), TITLE) == date(2026, 12, 2)
    assert personal.wellfound_since(TODAY, _last(date(2026, 11, 20)), TITLE) == date(2026, 11, 20)


def test_an_old_or_missing_window_starts_a_new_one() -> None:
    # Older than the age rule allows (a job in it could already have expired) ...
    assert personal.wellfound_since(TODAY, _last(date(2026, 10, 1)), TITLE) == date(2026, 12, 2)
    # ... the last run's day itself is still inside it ...
    edge = TODAY - personal.WELLFOUND_ANCHOR_MAX
    assert personal.wellfound_since(TODAY, _last(edge), TITLE) == edge
    assert personal.wellfound_since(TODAY, _last(edge - timedelta(days=1)), TITLE) == date(2026, 12, 2)
    # ... and a run from before the window was stored has none.
    assert personal.wellfound_since(TODAY, _last(None), TITLE) == date(2026, 12, 2)


def test_another_role_title_is_a_new_search_with_the_full_window() -> None:
    assert personal.wellfound_since(TODAY, _last(date(2026, 12, 8)), "data analyst") == date(
        2026, 12, 2
    )


def test_a_window_from_the_future_is_clamped_to_today() -> None:
    assert personal.wellfound_since(TODAY, _last(date(2027, 1, 5)), TITLE) == TODAY


def _wellfound(since: date, **fields: object) -> dict:
    query = SourceQuery(
        role_titles=fields.pop("role_titles", ("Backend Developer",)),  # type: ignore[arg-type]
        since=since,
        state_salt=fields.pop("state_salt", personal.state_salt(OWNER, ON, None)),  # type: ignore[arg-type]
        **fields,  # type: ignore[arg-type]
    )
    return ps.wellfound_input(query)


def test_wellfound_incremental_input_keeps_the_limit() -> None:
    built = _wellfound(date(2026, 12, 2))
    assert built["incrementalMode"] is True and built["stateKey"].startswith("cl-")
    assert built["maxResults"] == 30  # never lowered
    assert built["fromDate"] == "2026-12-02"
    plain = ps.wellfound_input(SourceQuery(role_titles=("SDE",), since=date(2026, 12, 2)))
    assert "incrementalMode" not in plain and "stateKey" not in plain


def test_two_limited_wellfound_runs_continue_in_one_state() -> None:
    """The reviewers' case: run 1 stops at its 30 and results are not date-sorted, so the
    cut-off jobs can only be reached by the actor's own state. Run 2, built from run 1 as
    stored (``window_from`` and the title), has the same date and the same key; so does run 3."""
    first = _wellfound(personal.wellfound_since(TODAY, None, TITLE))
    since = personal.wellfound_since(TODAY, _last(date.fromisoformat(first["fromDate"])), TITLE)
    second = _wellfound(since)
    third_since = personal.wellfound_since(
        TODAY + timedelta(days=1), _last(date.fromisoformat(second["fromDate"])), TITLE
    )
    third = _wellfound(third_since)
    assert first["fromDate"] == second["fromDate"] == third["fromDate"] == "2026-12-02"
    assert first["stateKey"] == second["stateKey"] == third["stateKey"]
    assert first["maxResults"] == second["maxResults"] == third["maxResults"] == 30


@pytest.mark.parametrize(
    "change",
    [
        {"since": date(2026, 12, 9)},
        {"role_titles": ("Data Analyst",)},
        {"job_types": ("internship",)},
        {"state_salt": personal.state_salt(uuid.uuid4(), ON, None)},
        {"state_salt": personal.state_salt(OWNER, ON, uuid.uuid4())},
    ],
)
def test_a_changed_wellfound_search_is_a_new_state_key(change: dict) -> None:
    since = change.pop("since", date(2026, 12, 2))
    assert _wellfound(since, **change)["stateKey"] != _wellfound(date(2026, 12, 2))["stateKey"]


def test_the_wellfound_state_key_ignores_case_and_spacing_only() -> None:
    base = _wellfound(date(2026, 12, 2))["stateKey"]
    assert _wellfound(date(2026, 12, 2), role_titles=(" BACKEND  developer",))["stateKey"] == base


def test_the_first_title_is_what_the_adapter_searches() -> None:
    assert personal.first_title(["  Backend   Developer ", "SDE"]) == "backend developer"
    assert personal.first_title(["", "  "]) == "software engineer"
    assert personal.first_title([]) == ps.WELLFOUND_DEFAULT_QUERY


# --------------------------------------------------------------------------- the specs


def test_the_manual_cooldown_values_are_pinned() -> None:
    assert personal.spec("naukri").manual_cooldown == timedelta(hours=2)
    assert personal.spec("wellfound").manual_cooldown == timedelta(hours=2)
    assert personal.spec("unstop").manual_cooldown == timedelta(hours=1)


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
    assert personal.WELLFOUND_ANCHOR_MAX.days < personal.INCREMENTAL_POSTED_DAYS
    assert personal.WELLFOUND_WINDOW.days == ps.WELLFOUND_WINDOW_DAYS


# --------------------------------------------------------------------------- posting dates


@pytest.mark.parametrize("value", ["20261216", 20261216, "1999-12-31T00:00:00Z", "2099-01-01T00:00:00Z", 4102444800])
def test_a_posting_date_before_2000_or_in_the_future_is_dropped(value: object) -> None:
    naukri = ps.naukri_item(
        {"jobId": "1", "title": "Engineer", "portalUrl": "https://www.naukri.com/j-1", "createdDate": value}
    )
    wellfound = ps.wellfound_item(
        {"id": "1", "title": "Engineer", "portalUrl": "https://wellfound.com/jobs/1", "postedAt": value}
    )
    assert naukri is not None and naukri.posted_at is None
    assert wellfound is not None and wellfound.posted_at is None


def test_a_sane_posting_date_is_kept() -> None:
    now = datetime.now(UTC)
    when = (now - timedelta(days=3)).isoformat()
    naukri = ps.naukri_item(
        {"jobId": "1", "title": "Engineer", "portalUrl": "https://www.naukri.com/j-1", "createdDate": when}
    )
    assert naukri is not None and naukri.posted_at is not None
    # A clock a few hours ahead is tolerated.
    ahead = (now + timedelta(hours=3)).isoformat()
    soon = ps.wellfound_item(
        {"id": "2", "title": "Engineer", "portalUrl": "https://wellfound.com/jobs/2", "postedAt": ahead}
    )
    assert soon is not None and soon.posted_at is not None


def test_unstop_posting_dates_get_the_same_guard() -> None:
    from app.adapters.job_boards import text as t

    assert t.sane_posted_at(None) is None
    assert t.sane_posted_at(datetime(1970, 1, 1, tzinfo=UTC)) is None
    assert t.sane_posted_at(datetime.now(UTC) + timedelta(days=30)) is None
    recent = datetime.now(UTC) - timedelta(days=1)
    assert t.sane_posted_at(recent) == recent
