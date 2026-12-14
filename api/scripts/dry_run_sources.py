"""Dry run of board and aggregator collection against the REAL public APIs, with no database
writes: fetch, map, relevance-filter, and report counts, timing and memory.

    uv run python scripts/dry_run_sources.py --boards 30 --aggregators
    uv run python scripts/dry_run_sources.py --ats lever --boards 10
    uv run python scripts/dry_run_sources.py --all            # every registry board (slow)

Concurrency and caps come from Settings (BOARD_CONCURRENCY, BOARD_MAX_RESPONSE_BYTES,
BOARD_DETAIL_MAX). Requests carry the polite CareerLaunchBot User-Agent.
"""

import argparse
import asyncio
import json
import sys
import time
import tracemalloc
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.adapters import job_boards  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.modules.listings.collection import _read_board as read_board  # noqa: E402
from app.modules.listings.collection import filter_postings  # noqa: E402
from app.ports.job_board import AGGREGATOR_SOURCES, Board, BoardFetchError  # noqa: E402

REGISTRY = Path(__file__).resolve().parents[1] / "app/modules/listings/data/company_boards.json"


def _rss_mb() -> float | None:
    try:
        import psutil  # type: ignore[import-not-found]
    except ImportError:
        return None
    return psutil.Process().memory_info().rss / 1024 / 1024


def _sample(rows: list[dict], count: int, ats: str | None) -> list[dict]:
    if ats:
        rows = [r for r in rows if r["ats"] == ats]
    if count >= len(rows):
        return rows
    # Spread over ATS and category: round-robin over (ats, category) groups.
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        groups.setdefault((row["ats"], row["category"]), []).append(row)
    picked: list[dict] = []
    while len(picked) < count:
        for key in sorted(groups):
            if groups[key] and len(picked) < count:
                group = groups[key]
                picked.append(group.pop(len(group) // 2))
    return picked


async def run(args: argparse.Namespace) -> None:
    settings = get_settings()
    rows = json.loads(REGISTRY.read_text(encoding="utf-8"))
    if args.only:
        wanted = {tuple(x.split("/", 1)) for x in args.only.split(",")}
        boards = [r for r in rows if (r["ats"], r["slug"]) in wanted]
    else:
        boards = rows if args.all else _sample(rows, args.boards, args.ats)
    client = job_boards.from_settings()
    tracemalloc.start()
    totals: Counter[str] = Counter()
    kept_samples: list[tuple[str, str, str, str]] = []
    errors: Counter[str] = Counter()
    batch_times: list[float] = []
    started = time.monotonic()
    rss_peak = _rss_mb() or 0.0
    try:
        step = settings.board_concurrency
        for start in range(0, len(boards), step):
            chunk = boards[start : start + step]
            t0 = time.monotonic()

            async def one(row: dict) -> None:
                board = Board(row["ats"], row["slug"], row["company_name"], row["category"])
                t1 = time.monotonic()
                # The same read as the board job: per-board timeout, detail deadline.
                tally = await read_board(client, board, settings.board_detail_max)
                if isinstance(tally, BoardFetchError):
                    errors[f"{row['ats']}:{tally.kind}"] += 1
                    print(f"  FAIL {row['ats']}/{row['slug']}: {tally.kind}")
                    return
                totals["boards_ok"] += 1
                totals["fetched"] += tally.fetched
                totals["kept"] += len(tally.kept)
                totals["details"] += tally.details
                totals.update(tally.rejected)
                totals[f"kept_{row['ats']}"] += len(tally.kept)
                for draft in tally.kept:
                    kept_samples.append(
                        (row["category"], draft.company_raw, draft.title, draft.location_raw)
                    )
                print(
                    f"  {row['ats']:<15} {row['slug']:<32} fetched={tally.fetched:<5} "
                    f"kept={len(tally.kept):<3} {time.monotonic() - t1:5.1f}s"
                )

            await asyncio.gather(*(one(r) for r in chunk))
            batch_times.append(time.monotonic() - t0)
            rss_peak = max(rss_peak, _rss_mb() or 0.0)

        if args.aggregators:
            for source in AGGREGATOR_SOURCES:
                t1 = time.monotonic()
                try:
                    postings = await client.list_aggregator(source)
                except BoardFetchError as exc:
                    print(f"  AGG FAIL {source}: {exc.kind}")
                    continue
                tally = await filter_postings(client, None, postings, detail_max=0)
                print(
                    f"  AGG {source:<11} fetched={tally.fetched:<4} kept={len(tally.kept):<3} "
                    f"rejected={dict(tally.rejected)} {time.monotonic() - t1:.1f}s"
                )
                for draft in tally.kept[:6]:
                    print(f"      - {draft.title} | {draft.company_raw} | {draft.location_raw}")
                rss_peak = max(rss_peak, _rss_mb() or 0.0)
    finally:
        await client.aclose()
    _, peak = tracemalloc.get_traced_memory()
    elapsed = time.monotonic() - started
    print("\n== boards:", len(boards), "| totals:", dict(totals))
    print("== errors:", dict(errors))
    if batch_times:
        print(
            f"== per {settings.board_concurrency}-board batch: avg "
            f"{sum(batch_times) / len(batch_times):.1f}s, max {max(batch_times):.1f}s; "
            f"total {elapsed:.1f}s"
        )
    print(f"== python heap peak (tracemalloc): {peak / 1024 / 1024:.1f} MiB", end="")
    print(f"; process RSS peak: {rss_peak:.0f} MiB" if rss_peak else "")
    print("== sample kept:")
    for category, company, title, location in kept_samples[: args.show]:
        print(f"   [{category}] {company} | {title} | {location}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--boards", type=int, default=30)
    parser.add_argument("--ats", choices=["greenhouse", "lever", "ashby", "smartrecruiters",
                                          "workable"])
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--only", help="comma-separated ats/slug boards, e.g. ashby/openai")
    parser.add_argument("--aggregators", action="store_true")
    parser.add_argument("--show", type=int, default=40)
    args = parser.parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
