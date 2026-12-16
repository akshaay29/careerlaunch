"""Story 2.3: the LinkedIn ProviderSource mapping for each allowlisted actor (items shaped
like the actors' documented samples), and the actor inputs (never a cookie or login)."""

from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import pytest

from app.adapters.apify import ApifyLinkedInSource
from app.adapters.apify import linkedin_source as ls
from app.core.config import Settings
from app.ports.source_adapter import ProviderSource, SourceQuery
from tests.provider_run_fixtures import (
    DESCRIPTION_WORD,
    FALLBACK,
    PRIMARY,
    curious_dataset,
    curious_item,
    harvest_item,
)


def test_satisfies_the_port_and_covers_the_default_allowlist() -> None:
    assert isinstance(ApifyLinkedInSource(), ProviderSource)
    assert ApifyLinkedInSource().source == "linkedin"
    # harvestapi needs full-account approval on Apify, so it is mapped but not allowlisted.
    assert Settings().apify_actors == (PRIMARY,)
    assert FALLBACK in ls.SUPPORTED_ACTORS
    assert set(Settings().apify_actors) <= set(ls.SUPPORTED_ACTORS)


# --------------------------------------------------------------------------- items


def test_curious_coder_item_maps_to_a_draft() -> None:
    (d,), rejected = ls.drafts_from_items(PRIMARY, [curious_item(1)])
    assert rejected == 0
    assert d.source == "linkedin" and d.source_job_id == "3692563201"
    assert d.url == "https://www.linkedin.com/jobs/view/3692563201/"  # no tracking params
    assert d.title == "Backend Engineering Intern 1"
    assert d.company_raw == "Facebook"
    assert d.location_raw == "Bengaluru, Karnataka, India"
    assert d.job_type == "internship"
    assert d.posted_at == datetime(2026, 11, 10, tzinfo=UTC)
    assert d.deadline is None
    assert DESCRIPTION_WORD in d.description
    # Only the ListingDraft fields survive: nothing else from the raw item.
    # (spec-personal-sources added a ``salary`` field: LinkedIn never maps one.)
    assert "Someone Private" not in repr(d) and d.model_dump()["salary"] == ""


def test_curious_coder_expiry_and_types() -> None:
    drafts, _ = ls.drafts_from_items(
        PRIMARY,
        [
            curious_item(1, employmentType="Full-time", expireAt="2026-12-01T00:00:00Z"),
            curious_item(2, employmentType="Contract", postedAt=None,
                         postedAtTimestamp=1_762_732_800_000),
            curious_item(3, id=3692563999),  # numeric id
        ],
    )
    # spec-fresher-polish: LinkedIn's "Contract" is a contract job.
    assert [d.job_type for d in drafts] == ["full_time", "contract", "internship"]
    assert drafts[0].deadline is None  # expireAt is a display expiry, not a deadline
    assert drafts[1].posted_at == datetime.fromtimestamp(1_762_732_800, UTC)
    assert drafts[2].source_job_id == "3692563999"


def test_harvestapi_item_maps_to_a_draft() -> None:
    (d,), rejected = ls.drafts_from_items(FALLBACK, [harvest_item(1)])
    assert rejected == 0
    assert d.source_job_id == "4227647590"
    assert d.url == "https://www.linkedin.com/jobs/view/4227647590/"
    assert d.title == "Associate Data Engineer 1"
    assert d.company_raw == "East Daley Analytics"
    assert d.location_raw == "Greenwood Village, CO"
    assert d.job_type == "full_time"
    assert d.posted_at == datetime(2026, 11, 12, 17, 12, 41, tzinfo=UTC)
    assert d.deadline is None  # the sample's expireAt is not an application deadline


def test_harvestapi_location_falls_back_to_parsed_text() -> None:
    item = harvest_item(1, location={"parsed": {"text": "Pune, India"}}, employmentType="internship")
    (d,), _ = ls.drafts_from_items(FALLBACK, [item])
    assert d.location_raw == "Pune, India" and d.job_type == "internship"


def test_bad_items_are_counted_not_raised() -> None:
    drafts, rejected = ls.drafts_from_items(PRIMARY, curious_dataset(8, 2))
    assert len(drafts) == 8 and rejected == 2
    drafts, rejected = ls.drafts_from_items(PRIMARY, curious_dataset(0, 4))
    assert drafts == [] and rejected == 4


@pytest.mark.parametrize(
    "overrides",
    [
        {"id": None},
        {"id": ""},
        {"id": "12ab"},
        {"id": True},
        {"title": None},
        {"title": "   "},
        {"title": "bad\x00title"},
    ],
)
def test_unusable_items(overrides: dict) -> None:
    assert ls.drafts_from_items(PRIMARY, [curious_item(1, **overrides)]) == ([], 1)


def test_unparseable_dates_are_dropped_not_rejected() -> None:
    (d,), rejected = ls.drafts_from_items(
        PRIMARY, [curious_item(1, postedAt="last tuesday", expireAt="soon")]
    )
    assert rejected == 0 and d.posted_at is None and d.deadline is None


def test_long_text_is_capped() -> None:
    (d,), _ = ls.drafts_from_items(
        PRIMARY, [curious_item(1, title="x" * 500, companyName="c" * 500)]
    )
    assert len(d.title) == 300 and len(d.company_raw) == 200


def test_duplicate_job_ids_kept_once() -> None:
    drafts, rejected = ls.drafts_from_items(PRIMARY, [curious_item(1), curious_item(1)])
    assert len(drafts) == 1 and rejected == 0


def test_unknown_actor_is_a_value_error() -> None:
    with pytest.raises(ValueError):
        ls.drafts_from_items("someone/else", [curious_item(1)])
    with pytest.raises(ValueError):
        ls.run_input("someone/else", SourceQuery(role_titles=("x",)))


# --------------------------------------------------------------------------- remote filter

REMOTE_URL = (
    "https://www.linkedin.com/jobs/search/?keywords=Backend+Intern+remote&location=Worldwide"
    "&geoId=92000000&f_TPR=r604800"
)
LOCATED_URL = (
    "https://www.linkedin.com/jobs/search/?keywords=Backend+Intern&location=India&f_TPR=r604800"
)


def test_remote_search_urls_are_recognised() -> None:
    assert ls.is_remote_search_url(REMOTE_URL)
    built = ls.run_input(PRIMARY, SourceQuery(role_titles=("Remote Engineer",)))["urls"]
    assert [ls.is_remote_search_url(u) for u in built] == [False, True]
    assert not ls.is_remote_search_url(LOCATED_URL)
    # A title ending in "remote" searched in a real place is a located search.
    assert not ls.is_remote_search_url(
        "https://www.linkedin.com/jobs/search/?keywords=Backend+remote&location=India"
    )
    for odd in (None, 3, "", "not a url", "https://x.test/?geoId=92000000"):
        assert not ls.is_remote_search_url(odd)


def test_remote_search_keeps_only_items_that_say_remote() -> None:
    items = [
        # Says remote in the location: kept as it is.
        curious_item(1, inputUrl=REMOTE_URL, location="Remote", descriptionText="Python."),
        # Says it only in the description: kept, its location marked (Remote).
        curious_item(2, inputUrl=REMOTE_URL, location="London, UK",
                     descriptionText="This role is fully REMOTE across Europe."),
        # Work from home / WFH in the title or description.
        curious_item(3, inputUrl=REMOTE_URL, title="SDE (Work-From-Home)", location="Pune"),
        curious_item(4, inputUrl=REMOTE_URL, location="Pune", descriptionText="WFH Fridays"),
        # Never says remote: an onsite job the guest search returned anyway.
        curious_item(5, inputUrl=REMOTE_URL, location="Austin, TX", descriptionText="Onsite."),
        # "Remotely" is not the word remote.
        curious_item(6, inputUrl=REMOTE_URL, location="Austin, TX",
                     descriptionText="Managed remotely."),
        # Says it is NOT remote.
        curious_item(7, inputUrl=REMOTE_URL, location="Remote friendly office",
                     descriptionText="This is not remote."),
        curious_item(8, inputUrl=REMOTE_URL, location="NYC",
                     descriptionText="Remote? No remote work, sorry."),
        # From a located search: never filtered.
        curious_item(9, inputUrl=LOCATED_URL, location="Bengaluru", descriptionText="Onsite."),
        # No inputUrl at all: kept as it is.
        curious_item(10, location="Bengaluru", descriptionText="Onsite."),
    ]
    mapped = ls.map_items(PRIMARY, items)
    ids = [int(d.source_job_id) - 3692563200 for d in mapped.drafts]
    assert ids == [1, 2, 3, 4, 9, 10]
    assert (mapped.unmappable, mapped.not_remote) == (0, 4)
    locations = {int(d.source_job_id) - 3692563200: d.location_raw for d in mapped.drafts}
    assert locations == {
        1: "Remote",
        2: "London, UK (Remote)",
        3: "Pune",  # the title says it
        4: "Pune (Remote)",
        9: "Bengaluru",
        10: "Bengaluru",
    }
    # The port's single rejected count includes the not-remote items.
    drafts, rejected = ls.drafts_from_items(PRIMARY, [*items, "not an object"])
    assert len(drafts) == 6 and rejected == 5


def test_a_dropped_remote_copy_never_hides_the_located_copy() -> None:
    items = [
        curious_item(1, inputUrl=REMOTE_URL, descriptionText="Onsite only."),
        curious_item(1, inputUrl=LOCATED_URL, descriptionText="Onsite only."),
    ]
    drafts, rejected = ls.drafts_from_items(PRIMARY, items)
    assert [d.location_raw for d in drafts] == ["Bengaluru, Karnataka, India"]
    assert rejected == 1


def test_the_remote_label_respects_the_location_cap() -> None:
    long_place = "x" * 400
    (d,), _ = ls.drafts_from_items(
        PRIMARY,
        [curious_item(1, inputUrl=REMOTE_URL, location=long_place, descriptionText="remote")],
    )
    assert d.location_raw.endswith(" (Remote)")
    assert len(d.location_raw) == ls.MAX_LOCATION_CHARS
    (empty,), _ = ls.drafts_from_items(
        PRIMARY, [curious_item(2, inputUrl=REMOTE_URL, location="", descriptionText="remote")]
    )
    assert empty.location_raw == "Remote"


def test_harvestapi_remote_located_items_are_filtered() -> None:
    def item(n: int, place: str, workplace: str = "on_site", **extra: object) -> dict:
        return harvest_item(
            n, location={"linkedinText": place}, workplaceType=workplace, **extra
        )

    items = [
        item(1, "Remote", "remote"),  # remote by workplace type: kept
        item(2, "Remote", descriptionText="Fully remote team."),  # says so: kept
        item(3, "Worldwide", descriptionText="Office in Paris."),  # neither: dropped
        item(4, "Remote", descriptionText="Hybrid, not remote."),  # says not: dropped
        item(5, "Remote", workRemoteAllowed=True, descriptionText="Office."),  # flag: kept
        item(6, "Pune, India", descriptionText="Office."),  # a located search: kept
        item(7, "Berlin", "remote"),  # remote elsewhere: kept and labelled
    ]
    mapped = ls.map_items(FALLBACK, items)
    places = {int(d.source_job_id) - 4227647589: d.location_raw for d in mapped.drafts}
    assert places == {
        1: "Remote",
        2: "Remote",
        5: "Remote",
        6: "Pune, India",
        7: "Berlin (Remote)",
    }
    assert mapped.not_remote == 2 and mapped.unmappable == 0


# --------------------------------------------------------------------------- input


QUERY = SourceQuery(
    role_titles=("Backend Intern", "Data Analyst"),
    locations=("Bengaluru", "Remote"),
    job_types=("internship", "full_time"),
    limit=100,
)


def _no_credentials(value: object) -> None:
    text = repr(value).lower()
    for word in ("cookie", "li_at", "login", "password", "session"):
        assert word not in text


def _q(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query)


def test_curious_coder_input() -> None:
    run_input = ls.run_input(PRIMARY, QUERY)
    _no_credentials(run_input)
    assert set(run_input) == {
        "urls",
        "limitPerSource",
        "scrapeCompany",
        "splitByLocation",
        "autoConvertToAiSearch",
    }
    assert run_input["scrapeCompany"] is False and run_input["splitByLocation"] is False
    # "Remote" in the Preferences is covered by the worldwide-remote search: 2 titles x
    # (Bengaluru + remote), the budget split evenly.
    assert len(run_input["urls"]) == 4 and run_input["limitPerSource"] == 25
    parts = urlsplit(run_input["urls"][0])
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://www.linkedin.com/jobs/search/"
    assert _q(run_input["urls"][0]) == {
        "keywords": ["Backend Intern"],
        "location": ["Bengaluru"],
        "f_TPR": ["r604800"],
        "f_JT": ["I,F"],
    }
    # The remote search: "<title> remote" worldwide, no f_WT (LinkedIn ignores it).
    assert _q(run_input["urls"][1]) == {
        "keywords": ["Backend Intern remote"],
        "location": ["Worldwide"],
        "geoId": ["92000000"],
        "f_TPR": ["r604800"],
        "f_JT": ["I,F"],
    }
    assert run_input["autoConvertToAiSearch"] is False  # f_JT stays a URL filter
    assert [_q(u)["keywords"][0] for u in run_input["urls"]] == [
        "Backend Intern",
        "Backend Intern remote",
        "Data Analyst",
        "Data Analyst remote",
    ]


def test_curious_coder_input_without_locations_or_types() -> None:
    """No Preferences location: India (any work mode) plus worldwide remote."""
    run_input = ls.run_input(PRIMARY, SourceQuery(role_titles=("SDE",), limit=50))
    india, remote = run_input["urls"]
    assert _q(india) == {"keywords": ["SDE"], "location": ["India"], "f_TPR": ["r604800"]}
    assert _q(remote) == {
        "keywords": ["SDE remote"],
        "location": ["Worldwide"],
        "geoId": ["92000000"],
        "f_TPR": ["r604800"],
    }
    assert run_input["limitPerSource"] == 25  # half the budget each


def test_only_the_remote_search_is_worldwide_remote() -> None:
    query = SourceQuery(role_titles=("a", "b"), locations=("Pune", "Delhi"), limit=60)
    urls = ls.run_input(PRIMARY, query)["urls"]
    assert len(urls) == 6
    assert not any("f_WT" in _q(u) for u in urls)
    remote = [u for u in urls if ls.is_remote_search_url(u)]
    assert [_q(u)["keywords"][0] for u in remote] == ["a remote", "b remote"]
    assert all(_q(u)["location"] == ["Worldwide"] for u in remote)
    assert {_q(u)["location"][0] for u in urls if u not in remote} == {"Pune", "Delhi"}


def test_remote_like_and_duplicate_locations_are_folded() -> None:
    query = SourceQuery(
        role_titles=("a",),
        locations=("Remote", "pune", "Pune", " Work  from home ", "ANYWHERE", "WFH"),
    )
    plan = ls.plan_searches(query)
    assert plan.titles == ("a",) and plan.locations == ("pune",)
    only_remote = SourceQuery(role_titles=("a",), locations=("Remote", "Worldwide"))
    assert ls.plan_searches(only_remote).locations == ("India",)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Remote, India", "India"),
        ("India (Remote)", "India"),
        ("Remote - India", "India"),
        ("WFH Bangalore", "Bangalore"),
        ("Pune / Remote", "Pune"),
        ("work-from-home, Hyderabad", "Hyderabad"),
        ("Anywhere in India", "India"),
        ("remote", None),
        ("  (Remote)  ", None),
        ("Work From Home", None),
        ("Bengaluru, Karnataka, India", "Bengaluru, Karnataka, India"),
        ("Remotely", "Remotely"),  # a whole word only
        ("   ", None),
    ],
)
def test_remote_words_are_stripped_from_locations(raw: str, expected: str | None) -> None:
    assert ls.clean_location(raw) == expected


def test_remote_ish_locations_search_their_remainder_once() -> None:
    query = SourceQuery(
        role_titles=("a",), locations=("Remote, India", "India (Remote)", "Remote")
    )
    plan = ls.plan_searches(query)
    assert plan.locations == ("India",)
    assert plan.searches == (("a", "India"), ("a", None))


def _query(titles: int, locations: int) -> SourceQuery:
    return SourceQuery(
        role_titles=tuple(f"t{i}" for i in range(titles)),
        locations=tuple(f"l{i}" for i in range(locations)),
        limit=100,
    )


# (titles, Preferences locations) -> (locations kept, titles with the remote search)
_BUDGET = {
    (1, 0): (1, 1),  # India
    (1, 1): (1, 1),
    (1, 3): (3, 1),
    (1, 9): (9, 1),
    (5, 0): (1, 5),
    (5, 1): (1, 5),
    (5, 3): (1, 5),
    (5, 9): (1, 5),
    (9, 0): (1, 1),
    (9, 1): (1, 1),
    (9, 3): (1, 1),
    (9, 9): (1, 1),
    (10, 0): (1, 0),
    (10, 1): (1, 0),
    (10, 3): (1, 0),
    (10, 9): (1, 0),
}


@pytest.mark.parametrize(("titles", "locations"), sorted(_BUDGET))
def test_every_title_is_searched_within_the_budget(titles: int, locations: int) -> None:
    """Locations shrink first (down to one); then the remote search goes on as many titles
    as still fit, the first ones first. Every title is always searched in a location."""
    kept, remote = _BUDGET[(titles, locations)]
    plan = ls.plan_searches(_query(titles, locations))
    assert plan.titles == tuple(f"t{i}" for i in range(titles))
    assert len(plan.locations) == kept
    assert plan.locations == (("India",) if locations == 0 else tuple(f"l{i}" for i in range(kept)))
    assert len(plan.searches) == titles * kept + remote <= ls.MAX_SEARCHES
    assert [t for t, place in plan.searches if place is None] == [f"t{i}" for i in range(remote)]
    for title in plan.titles:
        assert {place for t, place in plan.searches if t == title} >= set(plan.locations)
    assert plan.counts() == {
        "searches": titles * kept + remote,
        "titles_dropped": 0,
        "locations_dropped": max(0, locations - kept),
        "remote_dropped": titles - remote,
    }
    urls = ls.run_input(PRIMARY, _query(titles, locations))["urls"]
    assert len(urls) == len(plan.searches)
    assert ls.search_counts(PRIMARY, _query(titles, locations)) == plan.counts()


def test_the_remote_search_exists_whenever_titles_are_under_the_cap() -> None:
    for titles in range(1, ls.MAX_SEARCHES):
        for locations in (0, 1, 3, 9, 20):
            assert ls.plan_searches(_query(titles, locations)).remote_titles >= 1


def test_titles_past_the_cap_are_dropped_and_counted() -> None:
    plan = ls.plan_searches(_query(12, 2))
    assert len(plan.titles) == ls.MAX_SEARCHES and plan.titles[-1] == "t9"
    assert plan.counts() == {
        "searches": 10,
        "titles_dropped": 2,
        "locations_dropped": 1,
        "remote_dropped": 10,
    }


def test_duplicate_titles_are_searched_once() -> None:
    plan = ls.plan_searches(SourceQuery(role_titles=("SDE", "sde", " SDE ")))
    assert plan.titles == ("SDE",)


def test_harvestapi_input_never_sets_the_cookie() -> None:
    run_input = ls.run_input(FALLBACK, QUERY)
    _no_credentials(run_input)
    assert "cookie" not in run_input
    assert run_input == {
        "searchQueries": ["Backend Intern", "Data Analyst"],
        "locations": ["Bengaluru"],
        "maxItems": 50,
        "employmentType": ["internship", "full-time"],
        "postedLimit": "week",
    }
    minimal = ls.run_input(FALLBACK, SourceQuery(role_titles=("SDE",), limit=10))
    assert minimal == {
        "searchQueries": ["SDE"],
        "locations": ["India"],
        "maxItems": 10,
        "postedLimit": "week",
    }


def test_harvestapi_input_respects_max_searches() -> None:
    """harvestapi searches every title in every located place and never worldwide-remote
    (unsupported by the actor), so ``remote_dropped`` is every title."""
    query = _query(4, 4)  # the plan: 4 titles x (1 location + remote)
    run_input = ls.run_input(FALLBACK, query)
    assert run_input["searchQueries"] == ["t0", "t1", "t2", "t3"]
    assert run_input["locations"] == ["l0"]
    assert run_input["maxItems"] == 25  # ceil(100 / 4)
    assert ls.search_counts(FALLBACK, query) == {
        "searches": 4,
        "titles_dropped": 0,
        "locations_dropped": 3,
        "remote_dropped": 4,
    }
    six = _query(6, 0)
    run_input = ls.run_input(FALLBACK, six)
    assert run_input["searchQueries"] == [f"t{i}" for i in range(6)]
    assert run_input["locations"] == ["India"]
    assert ls.search_counts(FALLBACK, six)["remote_dropped"] == 6
    assert ls.search_counts(PRIMARY, six)["remote_dropped"] == 2
    many_locations = SourceQuery(
        role_titles=("a", "b"), locations=tuple(f"l{i}" for i in range(12)), limit=10
    )
    capped = ls.run_input(FALLBACK, many_locations)
    assert capped["searchQueries"] == ["a", "b"]
    assert capped["locations"] == ["l0", "l1", "l2", "l3"]
    assert len(capped["searchQueries"]) * len(capped["locations"]) <= ls.MAX_SEARCHES


@pytest.mark.parametrize(
    "bad",
    [
        {"cookie": "x"},
        {"LinkedInCookies": ["x"]},
        {"nested": {"li_at": "x"}},
        {"list": [{"sessionId": "x"}]},
        {"loginEmail": "a"},
        {"password": "p"},
        {"urls": ["https://www.linkedin.com/jobs/search/?keywords=x&session_token=y"]},
        {"urls": ["https://www.linkedin.com/jobs/search/?li_at=y"]},
    ],
)
def test_credential_guard_rejects(bad: dict) -> None:
    with pytest.raises(ValueError):
        ls.check_no_credentials(bad)


def test_credential_guard_accepts_real_inputs() -> None:
    for actor in (PRIMARY, FALLBACK):
        ls.check_no_credentials(ls.run_input(actor, QUERY))


def test_run_input_refuses_a_mapping_that_adds_a_credential(monkeypatch: pytest.MonkeyPatch) -> None:
    def leaky(query: SourceQuery) -> dict:
        return {"searchQueries": ["x"], "proxy": {"cookie": "c"}}

    monkeypatch.setitem(ls._ACTORS, FALLBACK, (leaky, ls._harvestapi_item))
    with pytest.raises(ValueError):
        ls.run_input(FALLBACK, QUERY)
