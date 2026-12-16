"""The job-board adapters (spec-multi-source-collection): each provider's real response shape
(captured 2026-12-14, trimmed, in ``tests/fixtures/job_boards``) maps to drafts, and the HTTP
helper's caps, retries and error kinds. No network: httpx.MockTransport."""

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.adapters.job_boards import HttpJobBoardClient
from app.adapters.job_boards import text as t
from app.adapters.job_boards.ats import employment_job_type
from app.adapters.job_boards import ats as ats_module
from app.adapters.job_boards.http import (
    MAX_RETRY_AFTER,
    USER_AGENT,
    BodyGate,
    fetch_json,
    make_client,
)
from app.modules.listings.collection import filter_postings
from app.ports.job_board import Board, BoardFetchError, JobBoardClient, is_complete
from tests.fakes.job_board import FakeJobBoardClient, posting

FIXTURES = Path(__file__).parent / "fixtures" / "job_boards"


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class Recorder:
    """A MockTransport handler: answers by URL substring; records requests."""

    def __init__(self, routes: dict[str, Any]) -> None:
        self.routes = routes
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        for needle, answer in self.routes.items():
            if needle in str(request.url):
                if callable(answer):
                    return answer(request)
                if isinstance(answer, httpx.Response):
                    return answer
                return httpx.Response(200, json=answer)
        return httpx.Response(404, json={"error": "not found"})


async def no_sleep(_: float) -> None:
    return None


def client_for(routes: dict[str, Any], **kwargs: Any) -> tuple[HttpJobBoardClient, Recorder]:
    recorder = Recorder(routes)
    client = HttpJobBoardClient(
        transport=httpx.MockTransport(recorder), sleep=no_sleep, **kwargs
    )
    return client, recorder


def test_client_satisfies_port() -> None:
    client, _ = client_for({})
    assert isinstance(client, JobBoardClient)


# --------------------------------------------------------------------------- ATS mappings


async def test_greenhouse_maps_list_and_fetches_detail() -> None:
    payload = fixture("greenhouse")
    job = payload["jobs"][0]
    listing = {"jobs": [{**j, "content": None} for j in payload["jobs"]], "meta": payload["meta"]}
    client, recorder = client_for(
        {f"/jobs/{job['id']}": {"content": job["content"]}, "/boards/groww/jobs": listing}
    )
    board = Board("greenhouse", "groww", "Groww")
    postings = await client.list_board(board)
    assert len(postings) == 2
    first = postings[0]
    assert first.needs_detail
    draft = first.draft
    assert draft.source == "greenhouse"
    assert draft.source_job_id == f"groww:{job['id']}"
    assert draft.url == job["absolute_url"]
    assert draft.title == job["title"]
    assert draft.company_raw == "Groww"
    assert "India" in draft.location_raw
    assert draft.posted_at is not None and draft.posted_at.tzinfo is not None
    described = await client.describe(board, first)
    assert not described.needs_detail
    # The entity-escaped HTML is unescaped and stripped.
    assert "About Groww" in described.draft.description
    assert "<" not in described.draft.description
    assert recorder.requests[0].headers["user-agent"] == USER_AGENT
    assert recorder.requests[0].url.params["content"] == "true"
    await client.aclose()


async def test_greenhouse_list_carries_content_so_no_detail_call() -> None:
    payload = fixture("greenhouse")
    client, recorder = client_for({"/boards/groww/jobs": payload})
    postings = await client.list_board(Board("greenhouse", "groww", "Groww"))
    assert len(recorder.requests) == 1
    assert recorder.requests[0].url.params["content"] == "true"
    assert all(not p.needs_detail for p in postings)
    assert "About Groww" in postings[0].draft.description
    await client.aclose()


async def test_greenhouse_content_over_the_cap_falls_back_to_the_plain_list() -> None:
    payload = fixture("greenhouse")
    plain = {"jobs": [{**j, "content": None} for j in payload["jobs"]], "meta": payload["meta"]}
    big = {**payload, "padding": "x" * 200_000}

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=big if "content" in request.url.params else plain)

    max_bytes = len(json.dumps(plain)) + 1_000
    client, recorder = client_for({"/boards/groww/jobs": answer}, max_bytes=max_bytes)
    postings = await client.list_board(Board("greenhouse", "groww", "Groww"))
    assert [r.url.params.get("content") for r in recorder.requests] == ["true", None]
    assert len(postings) == 2 and all(p.needs_detail for p in postings)
    await client.aclose()


async def test_lever_maps_locations_commitment_and_workplace() -> None:
    payload = fixture("lever")["postings"]
    remote = {**payload[1], "workplaceType": "remote"}
    client, recorder = client_for({"/postings/mindtickle": [payload[0], remote]})
    postings = await client.list_board(Board("lever", "mindtickle", "Mindtickle"))
    assert recorder.requests[0].url.params["mode"] == "json"
    first, second = postings
    assert first.draft.title == payload[0]["text"]
    assert first.draft.url == payload[0]["hostedUrl"]
    assert "Pune" in first.draft.location_raw and "Bengaluru" in first.draft.location_raw
    assert first.draft.job_type == "full_time"
    assert first.draft.description
    assert not first.remote
    assert second.remote and second.draft.location_raw.startswith("Remote")


async def test_lever_slug_is_url_encoded_and_case_kept() -> None:
    client, recorder = client_for({"/postings/Sprinto": []})
    assert await client.list_board(Board("lever", "Sprinto", "Sprinto")) == []
    assert "/postings/Sprinto" in str(recorder.requests[0].url)


async def test_ashby_maps_remote_and_intern_and_skips_unlisted() -> None:
    payload = fixture("ashby")
    jobs = payload["jobs"]
    intern = {**jobs[1], "employmentType": "Intern", "id": "intern-1"}
    hidden = {**jobs[1], "isListed": False, "id": "hidden-1"}
    client, _ = client_for({"/job-board/openai": {"jobs": [jobs[0], intern, hidden]}})
    postings = await client.list_board(Board("ashby", "openai", "OpenAI"))
    assert [p.draft.source_job_id for p in postings] == [f"openai:{jobs[0]['id']}", "openai:intern-1"]
    first = postings[0]
    assert first.remote and "Remote" in first.draft.location_raw
    assert first.draft.url == jobs[0]["jobUrl"]
    assert first.draft.job_type == "full_time"
    assert postings[1].draft.job_type == "internship" and postings[1].entry_level


async def test_smartrecruiters_pages_maps_and_details() -> None:
    sample = fixture("smartrecruiters")
    page = sample["list"]
    entry = {**page["content"][1], "id": "999", "experienceLevel": {"id": "entry_level"}}
    first_page = {**page, "content": [page["content"][0], entry], "totalFound": 2}
    client, recorder = client_for(
        {"/postings/744000166877309": sample["detail_of_first"],
         "/companies/Freshworks/postings": first_page}
    )
    board = Board("smartrecruiters", "Freshworks", "Freshworks")
    postings = await client.list_board(board)
    assert len(postings) == 2
    assert len(recorder.requests) == 1  # totalFound reached: no second page
    first = postings[0]
    assert first.needs_detail
    assert "India" in first.draft.location_raw
    assert first.draft.location_raw.count(",") <= 2  # "Bengaluru, , India" tidied
    assert postings[1].entry_level
    described = await client.describe(board, first)
    assert described.draft.description
    assert described.draft.url == sample["detail_of_first"]["postingUrl"]


async def test_workable_widget_maps_and_spaces_requests() -> None:
    widget = fixture("workable")["widget"]
    sleeps: list[float] = []

    async def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    recorder = Recorder({"/widget/accounts/huggingface": widget})
    client = HttpJobBoardClient(
        transport=httpx.MockTransport(recorder), sleep=record_sleep, workable_spacing=10.0
    )
    board = Board("workable", "huggingface", "Hugging Face")
    postings = await client.list_board(board)
    assert recorder.requests[0].url.params["details"] == "true"
    first = postings[0]
    assert first.remote and first.draft.location_raw.startswith("Remote")
    assert "Paris" in first.draft.location_raw
    assert first.draft.url == widget["jobs"][0]["url"]
    assert first.draft.description
    await client.list_board(board)
    assert sleeps and 0 < sleeps[-1] <= 10.0  # the second call waited for the spacing


# --------------------------------------------------------------------------- aggregators


async def test_remoteok_skips_legal_notice_and_marks_remote() -> None:
    client, _ = client_for({"remoteok.com/api": fixture("remoteok")})
    postings = await client.list_aggregator("remoteok")
    assert len(postings) == 3
    assert all(p.remote for p in postings)
    assert postings[0].draft.location_raw == "Remote (US Only)"
    assert postings[0].draft.url.startswith("https://remoteOK.com/remote-jobs/")


async def test_himalayas_queries_pages_and_maps_restrictions() -> None:
    payload = fixture("himalayas")
    calls: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        page = int(request.url.params["page"])
        return httpx.Response(200, json={**payload, "jobs": payload["jobs"] if page == 1 else []})

    client, _ = client_for({"himalayas.app/jobs/api/search": answer})
    postings = await client.list_aggregator("himalayas")
    # Two queries, each stopping at its first empty page; duplicates folded by guid.
    assert len(calls) == 4
    assert len(postings) == 3
    by_title = {p.draft.title: p for p in postings}
    india = next(p for p in postings if "India" in p.draft.location_raw)
    assert india.draft.location_raw == "Remote (India)"
    worldwide = next(p for t_, p in by_title.items() if p.draft.location_raw.endswith("(Worldwide)"))
    assert worldwide.entry_level
    assert all(p.draft.url.startswith("https://himalayas.app/") for p in postings)


async def test_jobicy_maps_geo_and_level() -> None:
    client, recorder = client_for({"jobicy.com/api/jobs": fixture("jobicy")})
    postings = await client.list_aggregator("jobicy")
    assert len(recorder.requests) == 2
    assert len(postings) == 3
    accelerator = next(p for p in postings if "Accelerator" in p.draft.title)
    assert accelerator.entry_level
    assert accelerator.draft.location_raw == "Remote (APAC)"
    assert accelerator.draft.url.startswith("https://jobicy.com/jobs/")


async def test_unknown_aggregator_is_an_error() -> None:
    client, _ = client_for({})
    with pytest.raises(BoardFetchError):
        await client.list_aggregator("remotive")


# --------------------------------------------------------------------------- http helper


@pytest.mark.parametrize(
    ("status", "kind"),
    [(404, "http_404"), (403, "http_4xx"), (500, "http_5xx"), (429, "rate_limited")],
)
async def test_status_errors_have_kinds(status: int, kind: str) -> None:
    client, recorder = client_for({"boards-api": httpx.Response(status, text="nope")})
    with pytest.raises(BoardFetchError) as caught:
        await client.list_board(Board("greenhouse", "x", "X"))
    assert caught.value.kind == kind
    # 5xx and 429 are retried twice; a 4xx is not.
    assert len(recorder.requests) == (3 if status in (500, 429) else 1)


async def test_retry_then_success_honours_retry_after() -> None:
    answers = [httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200, json=[])]
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    async with make_client(httpx.MockTransport(lambda _: answers.pop(0))) as http:
        assert await fetch_json(http, "https://api.lever.co/v0/postings/x", sleep=sleep) == []
    assert waits == [7.0]


async def test_oversized_and_bad_payloads() -> None:
    big = httpx.Response(200, content=b"[" + b"1," * 50_000 + b"1]")
    async with make_client(httpx.MockTransport(lambda _: big)) as http:
        with pytest.raises(BoardFetchError) as caught:
            await fetch_json(http, "https://x.test/", max_bytes=1024, sleep=no_sleep)
    assert caught.value.kind == "too_large"
    client, _ = client_for({"boards-api": httpx.Response(200, text="<html>")})
    with pytest.raises(BoardFetchError) as caught:
        await client.list_board(Board("greenhouse", "x", "X"))
    assert caught.value.kind == "bad_payload"
    client, _ = client_for({"boards-api": {"unexpected": True}})
    with pytest.raises(BoardFetchError) as caught:
        await client.list_board(Board("greenhouse", "x", "X"))
    assert caught.value.kind == "bad_payload"


async def test_timeouts_are_retried_then_reported() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    async with make_client(httpx.MockTransport(boom)) as http:
        with pytest.raises(BoardFetchError) as caught:
            await fetch_json(http, "https://x.test/", sleep=no_sleep)
    assert caught.value.kind == "timeout"


async def test_bad_items_are_skipped_not_raised() -> None:
    jobs = [
        {"id": 1, "title": "", "absolute_url": "https://x.test/1"},
        {"id": 2, "title": "Backend Intern", "absolute_url": "javascript:alert(1)"},
        {"title": "No id", "absolute_url": "https://x.test/3"},
        "not a dict",
        {"id": 4, "title": "Backend Intern", "absolute_url": "https://x.test/4",
         "location": {"name": "Pune, India"}},
    ]
    client, _ = client_for({"boards-api": {"jobs": jobs}})
    postings = await client.list_board(Board("greenhouse", "x", "X"))
    assert [p.draft.source_job_id for p in postings] == ["x:4"]


async def test_describe_failure_returns_posting_unchanged() -> None:
    client, _ = client_for({"/jobs/4": httpx.Response(500)})
    board = Board("greenhouse", "x", "X")
    client_list, _ = client_for(
        {"boards-api": {"jobs": [{"id": 4, "title": "SDE Intern",
                                  "absolute_url": "https://x.test/4"}]}}
    )
    posting = (await client_list.list_board(board))[0]
    assert await client.describe(board, posting) == posting


async def test_retry_after_is_clamped_and_garbage_falls_back_to_backoff() -> None:
    answers = [
        httpx.Response(503, headers={"Retry-After": "9999"}),
        httpx.Response(429, headers={"Retry-After": "soon"}),
        httpx.Response(200, json={"ok": 1}),
    ]
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    async with make_client(httpx.MockTransport(lambda _: answers.pop(0))) as http:
        assert await fetch_json(http, "https://x.test/", sleep=sleep) == {"ok": 1}
    assert waits == [MAX_RETRY_AFTER, 1.5**2]


async def test_workable_spacing_also_applies_between_retries() -> None:
    answers = [httpx.Response(429, headers={"Retry-After": "1"}), httpx.Response(200, json={})]
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    async with make_client(httpx.MockTransport(lambda _: answers.pop(0))) as http:
        await fetch_json(http, "https://x.test/", min_retry_wait=10.0, sleep=sleep)
    assert waits == [10.0]


async def test_network_errors_are_retried_then_reported() -> None:
    calls: list[int] = []

    def refuse(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise httpx.ConnectError("refused", request=request)

    async with make_client(httpx.MockTransport(refuse)) as http:
        with pytest.raises(BoardFetchError) as caught:
            await fetch_json(http, "https://x.test/", sleep=no_sleep)
    assert caught.value.kind == "network" and len(calls) == 3


async def test_a_streamed_body_without_length_is_cut_at_the_cap() -> None:
    sent: list[int] = []

    async def chunks():  # noqa: ANN202
        for n in range(1000):
            sent.append(n)
            yield b"x" * 1024

    def answer(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=chunks())

    async with make_client(httpx.MockTransport(answer)) as http:
        with pytest.raises(BoardFetchError) as caught:
            await fetch_json(http, "https://x.test/", max_bytes=8 * 1024, sleep=no_sleep)
    assert caught.value.kind == "too_large"
    assert len(sent) < 20  # aborted while streaming, never read whole


async def test_only_same_host_https_redirects_are_followed() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old":
            return httpx.Response(301, headers={"Location": "/new"})
        if request.url.path == "/new":
            return httpx.Response(200, json={"moved": True})
        if request.url.path == "/away":
            return httpx.Response(302, headers={"Location": "https://evil.test/x"})
        if request.url.path == "/plain":
            return httpx.Response(302, headers={"Location": "http://x.test/new"})
        return httpx.Response(302, headers={"Location": "/loop"})

    async with make_client(httpx.MockTransport(answer)) as http:
        assert await fetch_json(http, "https://x.test/old", sleep=no_sleep) == {"moved": True}
        for path in ("/away", "/plain", "/loop"):
            with pytest.raises(BoardFetchError) as caught:
                await fetch_json(http, f"https://x.test{path}", sleep=no_sleep)
            assert caught.value.kind == "redirect"


async def test_a_large_body_is_read_alone() -> None:
    gate = BodyGate(large_bytes=10)
    order: list[str] = []
    small_in = asyncio.Event()
    release_small = asyncio.Event()

    async def small() -> None:
        async with gate.hold():
            small_in.set()
            order.append("small start")
            await release_small.wait()
            order.append("small end")

    async def large() -> None:
        await small_in.wait()
        async with gate.hold() as held:
            await held.go_large()
            order.append("large")

    async def late() -> None:
        await asyncio.sleep(0.01)
        async with gate.hold():
            order.append("late")

    tasks = [asyncio.create_task(c()) for c in (small, large, late)]
    await asyncio.sleep(0.05)
    assert order == ["small start"]  # the large body waits; the late one queues behind it
    release_small.set()
    await asyncio.gather(*tasks)
    assert order == ["small start", "small end", "large", "late"]


async def test_smartrecruiters_page_cap_marks_the_read_incomplete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ats_module, "SMARTRECRUITERS_MAX_PAGES", 2)
    item = fixture("smartrecruiters")["list"]["content"][0]

    def answer(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        return httpx.Response(
            200, json={"content": [{**item, "id": str(offset)}], "totalFound": 5000}
        )

    client, recorder = client_for({"/companies/Big/postings": answer})
    postings = await client.list_board(Board("smartrecruiters", "Big", "Big"))
    assert len(recorder.requests) == 2 and len(postings) == 2
    assert not is_complete(postings)
    assert postings.company_name == item["company"]["name"]  # type: ignore[attr-defined]


async def test_a_malformed_detail_keeps_the_posting(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = client_for({"/jobs/4": {"id": 4, "content": ["<p>a</p>"]}})
    board = Board("greenhouse", "x", "X")
    item = posting("greenhouse", "x:4", needs_detail=True)
    # A list-typed ``content`` is tolerated...
    assert (await client.describe(board, item)).draft.title == item.draft.title

    # ...and any other mapper crash keeps the posting unchanged.
    def crash(_: Any) -> str:
        raise TypeError("unescape() argument must be str")

    monkeypatch.setattr(ats_module, "greenhouse_description", crash)
    assert await client.describe(board, item) == item


async def test_details_are_capped_and_stop_at_the_deadline() -> None:
    board = Board("greenhouse", "x", "X")
    many = [posting("greenhouse", f"x:{n}", needs_detail=True) for n in range(5)]
    fake = FakeJobBoardClient()
    tally = await filter_postings(fake, board, list(many), detail_max=2)
    assert len(tally.kept) == 5 and tally.details == 2 and len(fake.described) == 2
    late = await filter_postings(FakeJobBoardClient(), board, list(many), detail_max=5,
                                 deadline=0.0)
    assert late.details == 0 and len(late.kept) == 5


# --------------------------------------------------------------------------- text helpers


def test_text_helpers() -> None:
    assert t.html_to_text("&lt;p&gt;Hi &amp;amp; bye&lt;/p&gt;", unescape_first=True) == "Hi & bye"
    # spec-feed-ux: a list item keeps its bullet.
    assert t.html_to_text("<script>x()</script><p>a</p><li>b</li>") == "a\n\n• b"
    assert t.join_locations(["Pune", "pune", "", None], remote=True) == "Remote; Pune"
    assert len(t.join_locations([f"City {i}" for i in range(100)])) <= 200
    assert t.parse_datetime(1788944388738).year == 2026  # epoch ms (Lever createdAt)
    assert t.parse_datetime("2026-12-14T06:11:37.351Z").tzinfo is not None
    assert t.parse_datetime("2026-05-29") is not None
    assert t.parse_datetime("garbage") is None


@pytest.mark.parametrize(
    ("employment", "title", "expected"),
    [
        ("FullTime", "Engineer", "full_time"),
        ("Full-time", "Engineer", "full_time"),
        ("Intern", "Engineer", "internship"),
        (None, "Software Engineering Intern", "internship"),
        (None, "Internal Tools Engineer", None),
        ("Contract", "Engineer", None),
    ],
)
def test_employment_job_type(employment: str | None, title: str, expected: str | None) -> None:
    assert employment_job_type(employment, title) == expected


# --------------------------------------------------------------------------- admin script


def _add_company_board_script() -> Any:
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "scripts" / "add_company_board.py"
    spec = importlib.util.spec_from_file_location("add_company_board", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_add_company_board_checks_the_smartrecruiters_company_name() -> None:
    script = _add_company_board_script()
    page = fixture("smartrecruiters")["list"]
    reported = page["content"][0]["company"]["name"]
    routes = {"/companies/Freshworks/postings": {**page, "totalFound": len(page["content"])}}

    client, _ = client_for(routes)
    ok = await script.verify(Board("smartrecruiters", "Freshworks", reported), client)
    assert isinstance(ok, tuple) and ok[0] == len(page["content"])

    client, _ = client_for(routes)
    wrong = await script.verify(Board("smartrecruiters", "Freshworks", "Someone Else"), client)
    assert isinstance(wrong, str) and reported in wrong


# --------------------------------------------------------------------------- attribution


def test_attribution_url_points_at_the_aggregator_page() -> None:
    from app.modules.listings.schemas import attribution_url

    # Himalayas: url is the company's application link; the link back is its job page.
    assert attribution_url("himalayas", "acme/jobs/sde", "https://jobs.acme.test/1") == (
        "https://himalayas.app/companies/acme/jobs/sde"
    )
    assert attribution_url("himalayas", "https://evil.test/x", "https://a.test/") is None
    assert attribution_url("himalayas", "acme/../../x", "https://a.test/") is None
    # Remote OK and Jobicy: url already is their job page.
    assert attribution_url("remoteok", "1", "https://remoteok.com/remote-jobs/1") == (
        "https://remoteok.com/remote-jobs/1"
    )
    assert attribution_url("jobicy", "9", "https://jobicy.com/jobs/9") == "https://jobicy.com/jobs/9"
    for source in ("linkedin", "greenhouse", "manual"):
        assert attribution_url(source, "x:1", "https://x.test/1") is None
