"""Offline unit tests for semantic cache guard hashes, threshold, and pipeline reuse."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from legal.answer.act_catalog import ActResolution, CatalogAct
from legal.answer.interfaces import ANSWER_PATH_VERSION
from legal.answer.pipeline import AnswerPipeline, format_sse_events
from legal.answer.query_rewrite import RewriteResult
from legal.answer.schemas import (
    AnswerPayload,
    AnswerSentence,
    AskRequest,
    CitationMetadata,
    HistoryTurn,
    QueryPlan,
    RetrievedChunk,
)
from legal.answer.semantic_cache import (
    DEFAULT_SEMANTIC_CACHE_THRESHOLD,
    build_semantic_guard_hash,
)
from legal.core.ledger import SpendLedger


def _cos(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return dot / (na * nb) if na and nb else 0.0


class _InMemorySemanticCache:
    def __init__(self, threshold: float = DEFAULT_SEMANTIC_CACHE_THRESHOLD) -> None:
        self.threshold = threshold
        self.rows: list[tuple[str, str, list[float], dict[str, Any]]] = []

    def get(self, guard_hash: str, query_embedding: Sequence[float]) -> dict[str, Any] | None:
        best_sim = -1.0
        best_payload: dict[str, Any] | None = None
        for gh, _q, emb, payload in self.rows:
            if gh != guard_hash:
                continue
            sim = _cos(query_embedding, emb)
            if sim > best_sim:
                best_sim = sim
                best_payload = payload
        if best_payload is not None and best_sim >= self.threshold:
            return best_payload
        return None

    def set(
        self,
        guard_hash: str,
        question_norm: str,
        query_embedding: Sequence[float],
        payload: dict[str, Any],
    ) -> None:
        self.rows.append((guard_hash, question_norm, list(query_embedding), payload))


def test_semantic_guard_hash_isolates_variants() -> None:
    act = CatalogAct(title="The Explosive Substances Act, 1908", year=1908, status="indexed", act_id=7)
    res = ActResolution(act=act, matched_term="explosive substances act", score=(1, 3, 24))
    base = build_semantic_guard_hash(
        "Under section 3 of The Explosive Substances Act, 1908, what conduct is punishable?",
        resolution=res,
        include_repealed=False,
        language="en",
        llm_model="gpt-5.4-mini",
        answer_path_version=ANSWER_PATH_VERSION,
        index_version="idx_v1",
        crawl_version="crawl_v1",
    )
    # Paraphrase of same Act + section + year produces identical guard hash
    para = build_semantic_guard_hash(
        "What actions are punishable under section 3 of The Explosive Substances Act, 1908?",
        resolution=res,
        include_repealed=False,
        language="en",
        llm_model="gpt-5.4-mini",
        answer_path_version=ANSWER_PATH_VERSION,
        index_version="idx_v1",
        crawl_version="crawl_v1",
    )
    assert base == para

    # Different section -> different guard
    diff_sec = build_semantic_guard_hash(
        "Under section 4 of The Explosive Substances Act, 1908, what conduct is punishable?",
        resolution=res,
        include_repealed=False,
        language="en",
        llm_model="gpt-5.4-mini",
        answer_path_version=ANSWER_PATH_VERSION,
        index_version="idx_v1",
        crawl_version="crawl_v1",
    )
    assert diff_sec != base

    # Different include_repealed -> different guard
    diff_rep = build_semantic_guard_hash(
        "Under section 3 of The Explosive Substances Act, 1908, what conduct is punishable?",
        resolution=res,
        include_repealed=True,
        language="en",
        llm_model="gpt-5.4-mini",
        answer_path_version=ANSWER_PATH_VERSION,
        index_version="idx_v1",
        crawl_version="crawl_v1",
    )
    assert diff_rep != base

    # Different crawl_version -> different guard
    diff_crawl = build_semantic_guard_hash(
        "Under section 3 of The Explosive Substances Act, 1908, what conduct is punishable?",
        resolution=res,
        include_repealed=False,
        language="en",
        llm_model="gpt-5.4-mini",
        answer_path_version=ANSWER_PATH_VERSION,
        index_version="idx_v1",
        crawl_version="crawl_v2",
    )
    assert diff_crawl != base


@pytest.mark.asyncio
async def test_semantic_cache_hit_skips_rewriter_reuses_embedding_and_logs_zero_cost(
    tmp_path: Path,
) -> None:
    meta = CitationMetadata(
        chunk_id="act7_sec3_p0",
        act_id=7,
        act_title="The Explosive Substances Act, 1908",
        act_no="VI",
        year=1908,
        section_number="3",
        section_heading="Punishment",
        section_text="Any person who unlawfully or maliciously causes an explosion.",
        source_url="https://bdlaws.minlaw.gov.bd/act-87.html",
        crawled_at=datetime(2026, 12, 2, tzinfo=UTC),
        status="no_repeal_notice_found",
    )
    chunk = RetrievedChunk(
        chunk_id="act7_sec3_p0",
        section_id=10,
        act_id=7,
        text="Any person who unlawfully or maliciously causes an explosion.",
        score=0.9,
        metadata=meta,
    )

    embed_calls: list[str] = []
    passed_embeddings: list[Sequence[float] | None] = []
    rewriter_calls: list[str] = []

    def fake_embed(q: str) -> list[float]:
        embed_calls.append(q)
        if "abettor" in q.lower():
            return [0.0, 1.0, 0.0]
        if "actions" in q.lower():
            return [0.99, 0.14, 0.0]  # cosine ~0.99 with [1.0, 0.0, 0.0] -> >= 0.88
        return [1.0, 0.0, 0.0]

    class ReuseRetriever:
        def retrieve(
            self,
            plan: QueryPlan,
            *,
            limit_per_list: int = 8,
            act_title: str | None = None,
            relax_act_only: bool = False,
            query_embedding: Sequence[float] | None = None,
        ) -> list[RetrievedChunk]:
            del plan, limit_per_list, act_title, relax_act_only
            passed_embeddings.append(query_embedding)
            return [chunk]

    class StubLLM:
        def plan_query(self, question: str, history: list[HistoryTurn]) -> QueryPlan:
            del history
            return QueryPlan(standalone_query=question, targets=[], ask_about_repeal=False)

        def generate_answer(
            self,
            question: str,
            chunks: list[RetrievedChunk],
            plan: QueryPlan | None = None,
            *,
            allow_repealed: bool = False,
        ) -> AnswerPayload:
            del question, chunks, plan, allow_repealed
            return AnswerPayload(
                sentences=[
                    AnswerSentence(
                        sentence_text="Any person who unlawfully or maliciously causes an explosion.",
                        cited_chunk_ids=[chunk.chunk_id],
                    )
                ],
                abstained=False,
            )

    def fake_rewriter(orig: str, hist: list[str]) -> RewriteResult:
        del hist
        rewriter_calls.append(orig)
        return RewriteResult(rewritten=orig, used=False, reason="unchanged")

    sem_cache = _InMemorySemanticCache(threshold=0.88)
    ledger_path = tmp_path / "ledger.jsonl"
    ledger = SpendLedger(ledger_path, prices={})

    pipeline = AnswerPipeline(
        retriever=ReuseRetriever(),
        llm=StubLLM(),
        cache=None,
        rewriter=fake_rewriter,
        ledger=ledger,
        llm_model="gpt-5.4-mini",
        semantic_cache=sem_cache,
        embed_query_fn=fake_embed,
        index_version="idx_v1",
        crawl_version="crawl_v1",
    )

    # 1. Miss: embeds once, passes embedding to retriever, stores in semantic cache
    out1 = await pipeline.run(
        AskRequest(question="Under section 3 of The Explosive Substances Act, 1908, what conduct is punishable?")
    )
    assert out1.mode == "answered"
    assert out1.cache_hit is False
    assert len(embed_calls) == 1
    assert passed_embeddings[0] is not None
    assert len(rewriter_calls) == 1

    # 2. Paraphrase hit: same guard hash, cosine >= 0.88 -> skips rewriter, replays SSE, logs $0
    out2 = await pipeline.run(
        AskRequest(question="What actions are punishable under section 3 of The Explosive Substances Act, 1908?")
    )
    assert out2.mode == "answered"
    assert out2.cache_hit is True
    assert len(rewriter_calls) == 1  # rewriter was NOT called on semantic cache hit!
    sse = "".join(format_sse_events(out2))
    assert '"cache_hit": true' in sse

    entries = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()]
    assert entries[-1]["purpose"] == "semantic_cache_hit"
    assert entries[-1]["cost_usd"] == 0.0

    # 3. Near-miss (low cosine): misses semantic cache
    out3 = await pipeline.run(
        AskRequest(question="Under section 3 of The Explosive Substances Act, 1908, what about abettor?")
    )
    assert out3.cache_hit is False
    assert len(rewriter_calls) == 2


def test_default_semantic_cache_threshold_rejects_moderate_similarity() -> None:
    assert DEFAULT_SEMANTIC_CACHE_THRESHOLD == 0.95
    sem_cache = _InMemorySemanticCache(threshold=DEFAULT_SEMANTIC_CACHE_THRESHOLD)
    sem_cache.set(
        guard_hash="gh1",
        question_norm="deadlines under section 6a",
        query_embedding=[1.0, 0.0, 0.0],
        payload={"mode": "answered"},
    )
    # Cosine similarity = 0.90 (< 0.95) must miss
    assert sem_cache.get(guard_hash="gh1", query_embedding=[0.90, 0.43589, 0.0]) is None
    # Cosine similarity ~0.98 (>= 0.95) must hit
    assert sem_cache.get(guard_hash="gh1", query_embedding=[0.98, 0.199, 0.0]) == {"mode": "answered"}
