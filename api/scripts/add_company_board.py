"""add-company-board: verify a public company career board live, then add it to the registry.

Usage (from ``api/``)::

    uv run python scripts/add_company_board.py --ats greenhouse --slug stripe \
        --name Stripe --category big
    uv run python scripts/add_company_board.py --ats lever --slug Sprinto --name Sprinto \
        --category indian --json            # also add it to the checked-in registry JSON
    uv run python scripts/add_company_board.py --ats ashby --slug openai --verify-only

The board is read once through the same adapter the collection uses (polite User-Agent, size
cap, retries). It must answer with a valid board; SmartRecruiters and Workable answer an
unknown company with an empty board, so for them at least one open job is required, and a
SmartRecruiters board must report the same company name as ``--name``. The script prints the job count and how many postings pass the relevance filter.

Then the board is upserted into ``app.company_boards``: added, or re-enabled with its failure
count reset. ``--json`` also writes it into ``app/modules/listings/data/company_boards.json``,
which seeds new databases, keeping the file sorted. ``--no-db`` skips the database.

Needs ``--yes-prod`` to write to a database that is not on this machine, or with
``ENVIRONMENT=prod``, like ``block_listing.py``. Exit codes: 0 added (or verified), 1 the
board failed verification, 2 bad usage or refused.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.adapters import job_boards  # noqa: E402
from app.core.config import get_settings, is_loopback_database_url  # noqa: E402
from app.core.db import dispose_engine, get_sessionmaker  # noqa: E402
from app.modules.listings import repo  # noqa: E402
from app.modules.listings.collection import filter_postings  # noqa: E402
from app.modules.listings.fingerprint import normalize_company  # noqa: E402
from app.ports.job_board import (  # noqa: E402
    ATS_SOURCES,
    Board,
    BoardFetchError,
    JobBoardClient,
)

REGISTRY = Path(__file__).resolve().parents[1] / "app/modules/listings/data/company_boards.json"
CATEGORIES = ("big", "startup", "indian", "remote_first")
ALLOWED_ENVIRONMENTS = ("local", "ci")
NEEDS_A_JOB = ("smartrecruiters", "workable")


async def verify(board: Board, client: JobBoardClient | None = None) -> tuple[int, int] | str:
    """``(jobs, relevant)`` for a live board, or the reason it failed."""
    client = client or job_boards.from_settings()
    try:
        postings = await client.list_board(board)
        jobs = len(postings)
        reported = getattr(postings, "company_name", None)
        tally = await filter_postings(client, board, postings, detail_max=0)
    except BoardFetchError as exc:
        return exc.kind
    finally:
        await client.aclose()
    if board.ats in NEEDS_A_JOB and not jobs:
        return f"no open jobs ({board.ats} answers an unknown company with an empty board)"
    # SmartRecruiters slugs are easy to mistype into another company's board: the name the
    # board reports must match --name.
    if (
        board.ats == "smartrecruiters"
        and reported
        and normalize_company(reported) != normalize_company(board.company_name)
    ):
        return f"the board belongs to {reported!r}, not {board.company_name!r}"
    return jobs, len(tally.kept)


def write_json(entry: dict[str, str]) -> bool:
    """Add (or update) the entry in the registry JSON; returns whether the file changed."""
    rows = json.loads(REGISTRY.read_text(encoding="utf-8"))
    rows = [r for r in rows if (r["ats"], r["slug"]) != (entry["ats"], entry["slug"])] + [entry]
    rows.sort(key=lambda r: (r["ats"], r["slug"]))
    text = json.dumps(rows, indent=2, ensure_ascii=False) + "\n"
    if text == REGISTRY.read_text(encoding="utf-8"):
        return False
    REGISTRY.write_text(text, encoding="utf-8", newline="\n")
    return True


async def upsert(board: Board, category: str) -> int:
    try:
        async with get_sessionmaker()() as session:
            board_id = await repo.upsert_board(
                session,
                ats=board.ats,
                slug=board.slug,
                company_name=board.company_name,
                category=category,
            )
            await session.commit()
        return board_id
    finally:
        await dispose_engine()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="add-company-board", description=__doc__.splitlines()[0])
    parser.add_argument("--ats", required=True, choices=ATS_SOURCES)
    parser.add_argument("--slug", required=True, help="the board token, exactly as the API needs")
    parser.add_argument("--name", help="the company's display name (required unless verifying)")
    parser.add_argument("--category", choices=CATEGORIES, default="startup")
    parser.add_argument("--json", action="store_true", help="also add it to the registry JSON")
    parser.add_argument("--no-db", action="store_true", help="do not write to the database")
    parser.add_argument("--verify-only", action="store_true", help="only check the board")
    parser.add_argument("--yes-prod", action="store_true", help="allow a non-local database")
    args = parser.parse_args(argv)
    if not args.slug.strip() or len(args.slug) > 200:
        parser.error("--slug must be 1-200 characters")
    if not args.verify_only and not (args.name and args.name.strip()):
        parser.error("--name is required to add a board")
    if args.name and len(args.name) > 200:
        parser.error("--name must be at most 200 characters")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    board = Board(args.ats, args.slug.strip(), (args.name or args.slug).strip())
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    result = asyncio.run(verify(board), loop_factory=loop_factory)
    if isinstance(result, str):
        print(f"add-company-board: {args.ats}/{board.slug} failed verification: {result}",
              file=sys.stderr)
        return 1
    jobs, relevant = result
    print(f"add-company-board: {args.ats}/{board.slug} is live: {jobs} job(s), "
          f"{relevant} pass the relevance filter now")
    if args.verify_only:
        return 0
    if args.json:
        changed = write_json({
            "ats": board.ats, "slug": board.slug, "company_name": board.company_name,
            "category": args.category,
        })
        print(f"add-company-board: registry JSON {'updated' if changed else 'unchanged'}")
    if args.no_db:
        return 0
    settings = get_settings()
    local = is_loopback_database_url(settings.database_url.get_secret_value())
    if (settings.environment not in ALLOWED_ENVIRONMENTS or not local) and not args.yes_prod:
        print("add-company-board: refusing to write to a non-local or prod database without "
              "--yes-prod", file=sys.stderr)
        return 2
    board_id = asyncio.run(upsert(board, args.category), loop_factory=loop_factory)
    print(f"add-company-board: board {board_id} is enabled in app.company_boards")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
