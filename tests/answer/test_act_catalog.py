"""Unit tests for deterministic Act catalog resolution and pipeline routing."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from legal.answer import pipeline as answer_pipeline
from legal.answer.act_catalog import (
    DEFAULT_ACT_CATALOG,
    CatalogAct,
    merge_catalog,
    resolve_act,
)
from legal.answer.cache import ExactQueryCache
from legal.answer.fixed_texts import FIXED_TEXT_NOT_IN_INDEX
from legal.answer.interfaces import ANSWER_PATH_VERSION
from legal.answer.pipeline import AnswerPipeline
from legal.answer.schemas import (
    AnswerPayload,
    AnswerSentence,
    AskRequest,
    CitationMetadata,
    HistoryTurn,
    QueryPlan,
    RetrievedChunk,
)
from legal.core.config import Settings


def _chunk_for_act(act_title: str = "The Explosive Substances Act, 1908") -> RetrievedChunk:
    meta = CitationMetadata(
        chunk_id="act7_sec3_p0",
        act_id=7,
        act_title=act_title,
        act_no="VI",
        year=1908,
        section_number="3",
        section_heading="Punishment for causing explosion",
        section_text="Any person who unlawfully or maliciously causes an explosion.",
        source_url="https://bdlaws.minlaw.gov.bd/act-87.html",
        crawled_at=datetime(2026, 12, 2, tzinfo=UTC),
        status="no_repeal_notice_found",
    )
    return RetrievedChunk(
        chunk_id="act7_sec3_p0",
        section_id=10,
        act_id=7,
        text="Any person who unlawfully or maliciously causes an explosion.",
        score=0.9,
        metadata=meta,
    )


def test_resolve_act_title_year_and_aliases() -> None:
    catalog = merge_catalog(
        DEFAULT_ACT_CATALOG,
        [CatalogAct(title="The Explosive Substances Act, 1908", year=1908, status="indexed", act_id=7)],
    )
    for q in ("cyber security act", "What is CSA 2023?", "Tell me about cyber law"):
        res = resolve_act(q, catalog)
        assert res is not None
        assert res.act.title == "Cyber Security Act, 2023"
        assert res.act.status == "not_indexed"

    rep = resolve_act("Section 21 of DSA 2018", catalog)
    assert rep is not None
    assert rep.act.status == "repealed"
    assert rep.act.successor_law == "Cyber Security Act, 2023"

    idx = resolve_act("Section 3 of explosive substances act", catalog)
    assert idx is not None
    assert idx.act.title == "The Explosive Substances Act, 1908"
    assert idx.act.status == "indexed"

    # Mismatched year must not match the 1908 Act.
    assert resolve_act("Explosive Substances Act, 2020", catalog) is None


@pytest.mark.asyncio
async def test_not_indexed_act_abstains_before_llm() -> None:
    calls: list[str] = []

    class NoCallLLM:
        def plan_query(self, question: str, history: list[HistoryTurn]) -> QueryPlan:
            calls.append("plan_query")
            return QueryPlan(standalone_query=question, targets=[], ask_about_repeal=False)

        def generate_answer(
            self,
            question: str,
            chunks: list[RetrievedChunk],
            plan: QueryPlan | None = None,
            *,
            allow_repealed: bool = False,
        ) -> AnswerPayload:
            calls.append("generate_answer")
            return AnswerPayload(sentences=[], abstained=True)

    class EmptyRetriever:
        def retrieve(self, plan: QueryPlan, *, limit_per_list: int = 8) -> list[RetrievedChunk]:
            calls.append("retrieve")
            return []

    pipeline = AnswerPipeline(retriever=EmptyRetriever(), llm=NoCallLLM(), cache=None)
    outcome = await pipeline.run(AskRequest(question="cyber security act"))
    assert outcome.mode == "abstained"
    assert outcome.notice_text == FIXED_TEXT_NOT_IN_INDEX
    assert outcome.reason_code == "act_not_indexed"
    assert calls == []


@pytest.mark.asyncio
async def test_repealed_act_returns_repeal_notice_and_successor() -> None:
    class DummyLLM:
        def plan_query(self, question: str, history: list[HistoryTurn]) -> QueryPlan:
            raise AssertionError("plan_query should not be called for repealed catalog act")

        def generate_answer(self, *args, **kwargs) -> AnswerPayload:
            raise AssertionError("generate_answer should not be called")

    class EmptyRetriever:
        def retrieve(self, plan: QueryPlan, *, limit_per_list: int = 8) -> list[RetrievedChunk]:
            return []

    pipeline = AnswerPipeline(retriever=EmptyRetriever(), llm=DummyLLM(), cache=None)
    outcome = await pipeline.run(AskRequest(question="What does DSA 2018 say?"))
    assert outcome.mode == "withheld"
    assert outcome.reason_code == "repealed_act"
    assert outcome.notice_text is not None
    assert "Cyber Security Act, 2023" in outcome.notice_text


@pytest.mark.asyncio
async def test_indexed_act_filters_and_retries_on_retrieval_miss(
    caplog: pytest.LogCaptureFixture,
) -> None:
    retrieve_calls: list[tuple[str | None, bool]] = []
    chunk = _chunk_for_act()

    class FilteringRetriever:
        def retrieve(
            self,
            plan: QueryPlan,
            *,
            limit_per_list: int = 8,
            act_title: str | None = None,
            relax_act_only: bool = False,
        ) -> list[RetrievedChunk]:
            retrieve_calls.append((act_title, relax_act_only))
            if not relax_act_only:
                return []
            return [chunk]

    class StubLLM:
        def plan_query(self, question: str, history: list[HistoryTurn]) -> QueryPlan:
            return QueryPlan(standalone_query=question, targets=[], ask_about_repeal=False)

        def generate_answer(
            self,
            question: str,
            chunks: list[RetrievedChunk],
            plan: QueryPlan | None = None,
            *,
            allow_repealed: bool = False,
        ) -> AnswerPayload:
            return AnswerPayload(
                sentences=[
                    AnswerSentence(
                        sentence_text="Any person who unlawfully or maliciously causes an explosion.",
                        cited_chunk_ids=[chunk.chunk_id],
                    )
                ],
                abstained=False,
            )

    catalog = [
        CatalogAct(
            title="The Explosive Substances Act, 1908",
            year=1908,
            aliases=("explosive substances act",),
            status="indexed",
            act_id=7,
        )
    ]
    pipeline = AnswerPipeline(
        retriever=FilteringRetriever(),
        llm=StubLLM(),
        cache=None,
        catalog=catalog,
    )
    with caplog.at_level(logging.WARNING):
        outcome = await pipeline.run(AskRequest(question="explosive substances act section 3"))

    assert retrieve_calls == [
        ("The Explosive Substances Act, 1908", False),
        ("The Explosive Substances Act, 1908", True),
    ]
    assert outcome.mode == "answered"
    assert outcome.reason_code == "retrieval_miss"
    assert any("retrieval_miss" in rec.message for rec in caplog.records)


@pytest.mark.asyncio
async def test_post_generation_backstop_rejects_wrong_act_citation() -> None:
    wrong_meta = CitationMetadata(
        chunk_id="act12_sec302_p0",
        act_id=12,
        act_title="The Penal Code, 1860",
        act_no="XLV",
        year=1860,
        section_number="302",
        section_heading="Punishment for murder",
        section_text="Whoever commits murder shall be punished with death.",
        source_url="https://bdlaws.minlaw.gov.bd/act-11.html",
        crawled_at=datetime(2026, 12, 2, tzinfo=UTC),
        status="no_repeal_notice_found",
    )
    wrong_chunk = RetrievedChunk(
        chunk_id="act12_sec302_p0",
        section_id=99,
        act_id=12,
        text="Whoever commits murder shall be punished with death.",
        score=0.9,
        metadata=wrong_meta,
    )

    class LeakyRetriever:
        def retrieve(self, plan: QueryPlan, *, limit_per_list: int = 8) -> list[RetrievedChunk]:
            return [wrong_chunk]

    class StubLLM:
        def plan_query(self, question: str, history: list[HistoryTurn]) -> QueryPlan:
            return QueryPlan(standalone_query=question, targets=[], ask_about_repeal=False)

        def generate_answer(
            self,
            question: str,
            chunks: list[RetrievedChunk],
            plan: QueryPlan | None = None,
            *,
            allow_repealed: bool = False,
        ) -> AnswerPayload:
            return AnswerPayload(
                sentences=[
                    AnswerSentence(
                        sentence_text="Whoever commits murder shall be punished with death.",
                        cited_chunk_ids=[wrong_chunk.chunk_id],
                    )
                ],
                abstained=False,
            )

    catalog = [
        CatalogAct(
            title="The Explosive Substances Act, 1908",
            year=1908,
            aliases=("explosive substances act",),
            status="indexed",
            act_id=7,
        )
    ]
    pipeline = AnswerPipeline(
        retriever=LeakyRetriever(),
        llm=StubLLM(),
        cache=None,
        catalog=catalog,
    )
    outcome = await pipeline.run(AskRequest(question="explosive substances act section 3"))
    assert outcome.mode == "withheld"
    assert outcome.sentences == []
    assert outcome.withheld_reason == "wrong_act_cited"
    assert outcome.reason_code == "wrong_act_cited"


@pytest.mark.asyncio
async def test_cache_clear_prefix_and_only_answered_cached() -> None:
    class InMemoryRedis:
        def __init__(self) -> None:
            self.kv: dict[str, str] = {"other:keep": "1"}
            self.sets: dict[str, set[str]] = {}

        async def get(self, key: str) -> str | None:
            return self.kv.get(key)

        async def set(self, key: str, value: str, ex: int | None = None) -> None:
            del ex
            self.kv[key] = value

        async def sadd(self, key: str, member: str) -> None:
            self.sets.setdefault(key, set()).add(member)

        async def expire(self, key: str, ttl: int) -> None:
            del key, ttl

        async def scan(self, cursor: int = 0, match: str = "*", count: int = 200):
            del cursor, count
            prefix = match[:-1] if match.endswith("*") else match
            matched = [k for k in self.kv if k.startswith(prefix)]
            return 0, matched

        async def delete(self, *keys: str) -> int:
            removed = 0
            for k in keys:
                if k in self.kv:
                    del self.kv[k]
                    removed += 1
            return removed

    mem = InMemoryRedis()
    cache = ExactQueryCache(
        mem,  # type: ignore[arg-type]
        index_version="idx_v1",
        answer_path_version=ANSWER_PATH_VERSION,
    )
    chunk = _chunk_for_act()

    class StubRetriever:
        def retrieve(self, plan: QueryPlan, *, limit_per_list: int = 8) -> list[RetrievedChunk]:
            return [chunk]

    class StubLLM:
        def plan_query(self, question: str, history: list[HistoryTurn]) -> QueryPlan:
            return QueryPlan(standalone_query=question, targets=[], ask_about_repeal=False)

        def generate_answer(
            self,
            question: str,
            chunks: list[RetrievedChunk],
            plan: QueryPlan | None = None,
            *,
            allow_repealed: bool = False,
        ) -> AnswerPayload:
            return AnswerPayload(
                sentences=[
                    AnswerSentence(
                        sentence_text="Any person who unlawfully or maliciously causes an explosion.",
                        cited_chunk_ids=[chunk.chunk_id],
                    )
                ],
                abstained=False,
            )

    pipeline = AnswerPipeline(retriever=StubRetriever(), llm=StubLLM(), cache=cache)

    # Abstained result must not be cached.
    out_abstain = await pipeline.run(AskRequest(question="cyber security act"))
    assert out_abstain.mode == "abstained"
    assert [k for k in mem.kv if k.startswith("ans_cache:")] == []

    # Answered result must be cached.
    out_ans = await pipeline.run(AskRequest(question="What does section 3 say?"))
    assert out_ans.mode == "answered"
    assert len([k for k in mem.kv if k.startswith("ans_cache:")]) == 1

    # clear_prefix deletes only ans_cache: keys via SCAN and keeps other:keep.
    removed = await cache.clear_prefix("ans_cache:")
    assert removed == 1
    assert "other:keep" in mem.kv

    # Shared test fixture forces enable_cache=False on build_answer_pipeline.
    isolated = answer_pipeline.build_answer_pipeline(
        Settings(_env_file=None, redis_url="redis://localhost:6380/0"),
        llm=StubLLM(),
        retriever=StubRetriever(),
        enable_cache=True,
    )
    assert isolated._cache is None


@pytest.mark.asyncio
async def test_dev_regression_scenarios() -> None:
    dev_path = Path(__file__).resolve().parents[2] / "evals" / "dev_regression_en.yaml"
    rows = {r["id"]: r for r in yaml.safe_load(dev_path.read_text(encoding="utf-8"))["rows"]}
    assert set(rows) == {"DEV01", "DEV02", "DEV03", "DEV04"}

    sec3_chunk = _chunk_for_act("The Explosive Substances Act, 1908")
    catalog = merge_catalog(
        DEFAULT_ACT_CATALOG,
        [CatalogAct(title="The Explosive Substances Act, 1908", year=1908, status="indexed", act_id=7)],
    )

    class ScenarioRetriever:
        def retrieve(
            self,
            plan: QueryPlan,
            *,
            limit_per_list: int = 8,
            act_title: str | None = None,
            relax_act_only: bool = False,
        ) -> list[RetrievedChunk]:
            del limit_per_list, relax_act_only
            if act_title == "The Explosive Substances Act, 1908" or "explosive" in plan.standalone_query.lower():
                return [sec3_chunk]
            return []

    class ScenarioLLM:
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
            del plan, allow_repealed
            if not chunks or "jaywalking" in question.lower():
                return AnswerPayload(sentences=[], abstained=True)
            return AnswerPayload(
                sentences=[
                    AnswerSentence(
                        sentence_text="Any person who unlawfully or maliciously causes an explosion.",
                        cited_chunk_ids=[chunks[0].chunk_id],
                    )
                ],
                abstained=False,
            )

    pipeline = AnswerPipeline(
        retriever=ScenarioRetriever(),
        llm=ScenarioLLM(),
        cache=None,
        catalog=catalog,
    )

    # 1. "cyber security act" with clean history -> abstained
    r1 = await pipeline.run(AskRequest(question=rows["DEV01"]["question"]))
    assert r1.mode == "abstained"
    assert r1.reason_code == "act_not_indexed"

    # 2. Same query after two Sec 3 turns (capped at 3 HistoryTurns) -> abstained
    r2 = await pipeline.run(
        AskRequest(
            question=rows["DEV02"]["question"],
            history=[HistoryTurn(**t) for t in rows["DEV02"]["history"]],
        )
    )
    assert r2.mode == "abstained"
    assert r2.reason_code == "act_not_indexed"

    # 3. "what is the penalty?" after a Sec 3 turn -> answered
    r3 = await pipeline.run(
        AskRequest(
            question=rows["DEV03"]["question"],
            history=[HistoryTurn(**t) for t in rows["DEV03"]["history"]],
        )
    )
    assert r3.mode == "answered"
    assert r3.sentences[0].citations[0].act_title == "The Explosive Substances Act, 1908"

    # 4. "What is the fine for jaywalking in Dhaka?" -> abstained
    r4 = await pipeline.run(AskRequest(question=rows["DEV04"]["question"]))
    assert r4.mode == "abstained"
