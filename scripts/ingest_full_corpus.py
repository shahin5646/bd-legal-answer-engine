"""Full-corpus polite crawl, parse/upsert (0007 ON CONFLICT), and resumable embedding runner."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

import httpx

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT / "src"))

from legal.core.config import Settings  # noqa: E402
from legal.core.urls import canonicalize_url  # noqa: E402
from legal.crawl.hash_ring import ConsistentHashRing  # noqa: E402
from legal.crawl.politeness import PolitenessManager  # noqa: E402
from legal.crawl.store import InMemoryCrawlBackend, RawPageStore  # noqa: E402
from legal.crawl.worker import CrawlWorker  # noqa: E402
from legal.index.ingest import (  # noqa: E402
    build_openai_batch_embedder,
    embed_missing_english_chunks,
    ingest_raw_pages_to_postgres,
)

INDEX_URL = "http://bdlaws.minlaw.gov.bd/laws-of-bangladesh-chronological-index.html"


async def crawl_corpus(
    *,
    settings: Settings,
    raw_dir: Path,
    limit_acts: int | None = None,
) -> list[tuple[str, Path]]:
    """Politely crawl the index page and listed Act pages respecting crawl-policy.md."""
    raw_store = RawPageStore(raw_dir)
    backend = InMemoryCrawlBackend()
    politeness = PolitenessManager(
        user_agent=settings.crawler_user_agent,
        default_delay=settings.crawl_delay_seconds,
    )
    ring = ConsistentHashRing(["w0"])
    await backend.schedule("w0", INDEX_URL, 0.0)

    async with httpx.AsyncClient(timeout=settings.crawl_request_timeout_seconds) as client:
        worker = CrawlWorker(
            worker_id="w0",
            ring=ring,
            backend=backend,
            raw_store=raw_store,
            politeness=politeness,
            client=client,
            allowed_domains={"bdlaws.minlaw.gov.bd"},
            kill_switch=lambda: settings.crawl_kill_switch,
        )
        # Step 1: fetch index page
        await worker.run_until_empty(max_steps=1)

        # Drain discovered Act URLs up to limit_acts
        pages: list[tuple[str, Path]] = []
        steps = 0
        while not settings.crawl_kill_switch:
            if limit_acts is not None and len(pages) >= limit_acts:
                break
            url = await backend.pop_ready("w0", time.monotonic() + 10.0)
            if url is None:
                break
            norm = canonicalize_url(url, strip_lang=True)
            if not norm or "/act-details-" not in norm:
                await backend.ack_inflight("w0", url)
                continue
            decision = await worker.process_one(norm)
            await backend.ack_inflight("w0", url)
            if decision == "fetched" and raw_store.exists(norm):
                pages.append((norm, raw_store.path_for(norm)))
            steps += 1
        return pages


def main() -> None:
    parser = argparse.ArgumentParser(description="Full-corpus crawl, parse, and resumable embed.")
    parser.add_argument("--raw-dir", type=Path, default=_ROOT / "data" / "raw_full")
    parser.add_argument("--skip-crawl", action="store_true")
    parser.add_argument("--skip-embed", action="store_true")
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--limit-acts", type=int, default=None)
    args = parser.parse_args()

    settings = Settings(_env_file=_ROOT / ".env")
    if args.skip_crawl:
        raw_files = sorted(args.raw_dir.glob("*.html"))
        if args.limit_acts is not None:
            raw_files = raw_files[: args.limit_acts]
        pages = [(f"http://bdlaws.minlaw.gov.bd/{p.name}", p) for p in raw_files]
    else:
        pages = asyncio.run(
            crawl_corpus(settings=settings, raw_dir=args.raw_dir, limit_acts=args.limit_acts)
        )

    ingest_report = ingest_raw_pages_to_postgres(
        pages,
        database_url=settings.database_url,
        index_version=settings.index_version,
    )
    out: dict[str, object] = {
        "listed_count": ingest_report.listed_count,
        "parsed_count": ingest_report.parsed_count,
        "review_count": ingest_report.review_count,
        "inserted_acts": ingest_report.inserted_acts,
        "skipped_unchanged": ingest_report.skipped_unchanged,
        "total_chunks": ingest_report.total_chunks,
    }
    if not args.skip_embed:
        embedder = build_openai_batch_embedder(settings)
        embed_report = embed_missing_english_chunks(
            database_url=settings.database_url,
            embedder=embedder,
            languages=settings.answer_language_list(),
            batch_size=args.batch_size,
        )
        out["embedded_count"] = embed_report.embedded_count
        out["remaining_unembedded"] = embed_report.remaining_count
        out["embed_stopped_reason"] = embed_report.stopped_reason

    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
