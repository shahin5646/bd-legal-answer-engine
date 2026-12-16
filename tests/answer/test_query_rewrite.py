"""Offline unit tests for experimental Groq query rewriter, guardrails, and pipeline wiring."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from legal.answer.act_catalog import DEFAULT_ACT_CATALOG, CatalogAct
from legal.answer.cache import ExactQueryCache
from legal.answer.interfaces import ANSWER_PATH_VERSION
from legal.answer.pipeline import AnswerPipeline
from legal.answer.query_rewrite import (
    DEFAULT_REWRITE_MAX_TOKENS,
    RewriteResult,
    reset_rate_limit_cooldown,
    rewrite_query,
)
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


class _FakeGroqClient:
    def __init__(self, response_text: str | None = None, exc: Exception | None = None) -> None:
        self._response_text = response_text
        self._exc = exc
        self.calls: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._exc is not None:
            raise self._exc
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self._response_text))],
            usage=SimpleNamespace(prompt_tokens=42, completion_tokens=11),
        )


def _make_chunk(
    chunk_id: str = "act7_sec3_p0",
    act_title: str = "The Explosive Substances Act, 1908",
    section_number: str = "3",
) -> RetrievedChunk:
    meta = CitationMetadata(
        chunk_id=chunk_id,
        act_id=7,
        act_title=act_title,
        act_no="VI",
        year=1908,
        section_number=section_number,
        section_heading="Punishment for causing explosion",
        section_text="Any person who unlawfully or maliciously causes an explosion.",
        source_url="https://bdlaws.minlaw.gov.bd/act-87.html",
        crawled_at=datetime(2026, 12, 2, tzinfo=UTC),
        status="no_repeal_notice_found",
    )
    return RetrievedChunk(
        chunk_id=chunk_id,
        section_id=10,
        act_id=7,
        text="Any person who unlawfully or maliciously causes an explosion.",
        score=0.9,
        metadata=meta,
    )


def test_settings_query_rewrite_defaults() -> None:
    cfg = Settings(_env_file=None)
    assert cfg.query_rewrite_enabled is False
    assert cfg.query_rewrite_model == "openai/gpt-oss-120b"
    assert cfg.query_rewrite_timeout_s == 4.0


def test_groq_client_params_and_valid_rewrite() -> None:
    fake = _FakeGroqClient(
        json.dumps({"rewritten_query": "explosive substances unlawful explosion punishment"})
    )
    res = rewrite_query("what happens if someone blows up stuff?", [], client=fake)
    assert res.used is True
    assert res.reason == "rewritten"
    assert res.rewritten == "explosive substances unlawful explosion punishment"
    assert res.tokens_in == 42
    assert res.tokens_out == 11
    assert len(fake.calls) == 1
    assert fake.calls[0]["model"] == "openai/gpt-oss-120b"
    assert fake.calls[0]["reasoning_effort"] == "low"
    assert fake.calls[0]["max_tokens"] == DEFAULT_REWRITE_MAX_TOKENS
    assert fake.calls[0]["response_format"]["type"] == "json_schema"
    assert fake.calls[0]["response_format"]["json_schema"]["strict"] is True


def test_guardrail_rejects_invented_act_year_section_and_length() -> None:
    # Invented catalog Act
    fake_act = _FakeGroqClient(
        json.dumps({"rewritten_query": "What is the penalty under The Penal Code, 1860?"})
    )
    res_act = rewrite_query(
        "what is the penalty for explosion?",
        [],
        client=fake_act,
        catalog=[CatalogAct(title="The Penal Code, 1860", year=1860, status="indexed")],
    )
    assert res_act.used is False
    assert res_act.rewritten == "what is the penalty for explosion?"
    assert res_act.reason in {"guardrail_invented_act", "guardrail_invented_year"}

    # Invented non-catalog Act
    fake_uncat = _FakeGroqClient(
        json.dumps({"rewritten_query": "penalties under Digital Governance Act"})
    )
    res_uncat = rewrite_query("what is the penalty?", [], client=fake_uncat)
    assert res_uncat.used is False
    assert res_uncat.reason == "guardrail_invented_act"

    # Invented section number
    fake_sec = _FakeGroqClient(
        json.dumps({"rewritten_query": "penalty under section 99 for explosion"})
    )
    res_sec = rewrite_query("penalty for explosion", [], client=fake_sec)
    assert res_sec.used is False
    assert res_sec.reason == "guardrail_invented_section"

    # Length cap (> max(200, 2 * len(original)))
    fake_long = _FakeGroqClient(json.dumps({"rewritten_query": "word " * 60}))
    res_long = rewrite_query("short query", [], client=fake_long)
    assert res_long.used is False
    assert res_long.reason == "length_cap_exceeded"

    # Dropped repeal-intent wording
    fake_drop_repeal = _FakeGroqClient(
        json.dumps({"rewritten_query": "explosives punishment under Bangladesh statutes"})
    )
    res_repeal = rewrite_query("What is the old law on explosives?", [], client=fake_drop_repeal)
    assert res_repeal.used is False
    assert res_repeal.reason == "guardrail_dropped_repeal_intent"


def test_timeout_429_and_malformed_fall_back_to_original(caplog: pytest.LogCaptureFixture) -> None:
    reset_rate_limit_cooldown()
    try:
        with caplog.at_level(logging.WARNING):
            res_to = rewrite_query("explosion penalty", [], client=_FakeGroqClient(exc=TimeoutError("timed out")))
            assert res_to.used is False
            assert res_to.rewritten == "explosion penalty"
            assert res_to.reason == "timeout"

            err_429 = RuntimeError("rate limited")
            err_429.status_code = 429  # type: ignore[attr-defined]
            err_429.response = SimpleNamespace(headers={"retry-after": "2"})  # type: ignore[attr-defined]
            fake_429 = _FakeGroqClient(exc=err_429)
            res_429 = rewrite_query("explosion penalty", [], client=fake_429)
            assert res_429.used is False
            assert res_429.rewritten == "explosion penalty"
            assert res_429.reason == "rate_limit_429"

            # Subsequent call during Retry-After cooldown skips client and fails open.
            res_cd = rewrite_query("explosion penalty", [], client=fake_429)
            assert res_cd.used is False
            assert res_cd.reason == "rate_limit_cooldown"
            assert len(fake_429.calls) == 1

            reset_rate_limit_cooldown()
            res_bad = rewrite_query("explosion penalty", [], client=_FakeGroqClient(response_text="not json"))
            assert res_bad.used is False
            assert res_bad.rewritten == "explosion penalty"
            assert res_bad.reason == "malformed_output"

        assert any("timeout" in r.message for r in caplog.records)
    finally:
        reset_rate_limit_cooldown()


@pytest.mark.asyncio
async def test_pipeline_act_resolver_and_answer_prompt_use_original_not_rewrite() -> None:
    retrieve_queries: list[str] = []
    answer_prompts: list[str] = []
    rewriter_calls: list[str] = []
    c1 = _make_chunk("c1")
    c2 = _make_chunk("c2", section_number="4")

    class DualRetriever:
        def retrieve(self, plan: QueryPlan, *, limit_per_list: int = 8) -> list[RetrievedChunk]:
            del limit_per_list
            retrieve_queries.append(plan.standalone_query)
            if "expanded" in plan.standalone_query:
                return [c2, c1]
            return [c1]

    class RecordingLLM:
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
            answer_prompts.append(question)
            if not chunks or "jaywalking" in question.lower():
                return AnswerPayload(sentences=[], abstained=True)
            return AnswerPayload(
                sentences=[
                    AnswerSentence(
                        sentence_text="Any person who unlawfully or maliciously causes an explosion.",
                        cited_chunk_ids=[c1.chunk_id],
                    )
                ],
                abstained=False,
            )

    def fake_rewriter(orig: str, hist: list[str]) -> RewriteResult:
        del hist
        rewriter_calls.append(orig)
        return RewriteResult(
            rewritten=f"{orig} expanded statutory keywords",
            used=True,
            reason="rewritten",
            latency_ms=12.5,
            tokens_in=20,
            tokens_out=8,
        )

    pipeline = AnswerPipeline(
        retriever=DualRetriever(),
        llm=RecordingLLM(),
        cache=None,
        catalog=DEFAULT_ACT_CATALOG,
        rewriter=fake_rewriter,
    )

    # 1. Act resolver runs on ORIGINAL text -> abstains before rewriter for "the cyber law"
    cyber_out = await pipeline.run(AskRequest(question="What does the cyber law say about hacking?"))
    assert cyber_out.mode == "abstained"
    assert cyber_out.reason_code == "act_not_indexed"
    assert rewriter_calls == []

    # 2. Normal query: retrieves on BOTH original and rewrite, final prompt gets ORIGINAL
    ans_out = await pipeline.run(AskRequest(question="who blows up stuff?"))
    assert ans_out.mode == "answered"
    assert ans_out.rewrite_used is True
    assert ans_out.rewrite_reason == "rewritten"
    assert retrieve_queries == [
        "who blows up stuff?",
        "who blows up stuff? expanded statutory keywords",
    ]
    assert answer_prompts == ["who blows up stuff?"]
    assert len(ans_out.retrieved_refs) == 2

    # 3. Abstain row still abstains with rewriter on
    jay_out = await pipeline.run(AskRequest(question="What is the fine for jaywalking in Dhaka?"))
    assert jay_out.mode == "abstained"


def test_cache_key_differs_by_rewrite_flag_and_model() -> None:
    dummy_client: Any = SimpleNamespace()
    c_off = ExactQueryCache(
        dummy_client,
        index_version="idx1",
        answer_path_version=ANSWER_PATH_VERSION,
        query_rewrite_enabled=False,
        query_rewrite_model="openai/gpt-oss-120b",
    )
    c_on = ExactQueryCache(
        dummy_client,
        index_version="idx1",
        answer_path_version=ANSWER_PATH_VERSION,
        query_rewrite_enabled=True,
        query_rewrite_model="openai/gpt-oss-120b",
    )
    c_other_model = ExactQueryCache(
        dummy_client,
        index_version="idx1",
        answer_path_version=ANSWER_PATH_VERSION,
        query_rewrite_enabled=True,
        query_rewrite_model="llama-3.3-70b-versatile",
    )
    k_off = c_off.make_key("same query")
    k_on = c_on.make_key("same query")
    k_other = c_other_model.make_key("same query")
    assert k_off != k_on
    assert k_on != k_other
    assert "rw1:openai/gpt-oss-120b" in k_on


def test_dev_rewrite_candidates_yaml_has_8_tagged_rows() -> None:
    cand_path = Path(__file__).resolve().parents[2] / "evals" / "dev_rewrite_candidates_en.yaml"
    doc = yaml.safe_load(cand_path.read_text(encoding="utf-8"))
    rows = doc["rows"]
    assert len(rows) == 8
    assert all(r.get("tag") == "rewrite_candidate" for r in rows)
