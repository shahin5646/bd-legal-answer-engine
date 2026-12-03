"""CLI entry point for BD Legal Answer Engine (crawl, parse)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _run_crawl() -> int:
    """Run the 100-Act smoke crawl script (requires explicit invocation)."""
    import asyncio

    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from scripts.smoke_crawl import main as smoke_crawl_main

    asyncio.run(smoke_crawl_main())
    return 0


def _run_parse() -> int:
    """Run the smoke parser script on saved raw HTML."""
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from scripts.parse_smoke_100 import main as parse_smoke_main

    parse_smoke_main()
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level argument parser with crawl and parse subcommands."""
    parser = argparse.ArgumentParser(
        prog="legal",
        description="BD Legal Answer Engine CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("crawl", help="Run the configured smoke crawl")
    sub.add_parser("parse", help="Parse crawled HTML into structured Acts and chunks")

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "crawl":
        return _run_crawl()
    if args.command == "parse":
        return _run_parse()
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
