"""Offline integration tests for Phase 1 full-corpus ingestion and resumable embedding."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import httpx
import psycopg
import pytest

from legal.core.config import Settings
from legal.core.ledger import PriceNotConfiguredError, SpendLimitError
from legal.crawl.hash_ring import ConsistentHashRing
from legal.crawl.politeness import PolitenessManager
from legal.crawl.store import InMemoryCrawlBackend, RawPageStore
from legal.crawl.worker import CrawlWorker
from legal.index.ingest import (
    build_openai_batch_embedder,
    embed_missing_english_chunks,
    ingest_raw_pages_to_postgres,
)
from mockweb.app import create_mock_farm


class _FlakyThenOkEmbedder:
    """Succeeds on first batch, simulates SpendLimitError on second, succeeds on resume."""

    def __init__(self, *, fail_on_call: int | None = 2) -> None:
        self.calls = 0
        self.fail_on_call = fail_on_call

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        if self.fail_on_call is not None and self.calls == self.fail_on_call:
            raise SpendLimitError("simulated daily spend cap")
        return [[0.01] * 3072 for _ in texts]


@pytest.mark.integration
@pytest.mark.asyncio
async def test_phase1_mockweb_ingest_and_resumable_embedding(
    tmp_path: Path, isolated_test_db: str
) -> None:
    farm = create_mock_farm(default_crawl_delay=0.01, slow_delay=0.01, rate_limit_failures=0)
    raw_store = RawPageStore(tmp_path / "raw")
    backend = InMemoryCrawlBackend()
    politeness = PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.01)
    domain = "statute-hub-04.example.test"
    urls = [
        f"http://{domain}/act-details-1.html",
        f"http://{domain}/act-details-2.html",
    ]
    for u in urls:
        await backend.schedule("w0", u, 0.0)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=farm)) as client:
        worker = CrawlWorker(
            worker_id="w0",
            ring=ConsistentHashRing(["w0"]),
            backend=backend,
            raw_store=raw_store,
            politeness=politeness,
            client=client,
            allowed_domains={domain},
        )
        await worker.run_until_empty(max_steps=10)

    pages = [(u, raw_store.path_for(u)) for u in urls]
    rep1 = ingest_raw_pages_to_postgres(pages, database_url=isolated_test_db)
    assert rep1.listed_count == 2
    assert rep1.parsed_count == 2
    assert rep1.review_count == 0
    assert rep1.inserted_acts == 2
    assert rep1.total_chunks == 2

    # Idempotent re-run skips unchanged (url, content_hash) via migration 0007
    rep2 = ingest_raw_pages_to_postgres(pages, database_url=isolated_test_db)
    assert rep2.inserted_acts == 0
    assert rep2.skipped_unchanged == 2

    # Resumable embedding: first pass stops on batch 2 (1 embedded, 1 remaining)
    flaky = _FlakyThenOkEmbedder(fail_on_call=2)
    emb1 = embed_missing_english_chunks(
        database_url=isolated_test_db, embedder=flaky, batch_size=1
    )
    assert emb1.embedded_count == 1
    assert emb1.remaining_count == 1
    assert emb1.stopped_reason == "stopped:SpendLimitError"

    # Resume embeds only the remaining 1 chunk
    ok_embedder = _FlakyThenOkEmbedder(fail_on_call=None)
    emb2 = embed_missing_english_chunks(
        database_url=isolated_test_db, embedder=ok_embedder, batch_size=1
    )
    assert emb2.embedded_count == 1
    assert emb2.remaining_count == 0
    assert emb2.stopped_reason == "completed"

    with psycopg.connect(isolated_test_db) as conn:
        non_null = conn.execute(
            "SELECT count(*) FROM chunks WHERE embedding_openai_3_large IS NOT NULL"
        ).fetchone()[0]
        assert non_null == 2


def test_phase1_unpriced_embedder_refused_negative_control(tmp_path: Path) -> None:
    cfg = Settings(
        _env_file=None,
        openai_api_key="sk-test",
        openai_embed_price_per_1m=None,
        spend_ledger_path=str(tmp_path / "ledger.jsonl"),
    )
    with pytest.raises(PriceNotConfiguredError):
        build_openai_batch_embedder(cfg)
