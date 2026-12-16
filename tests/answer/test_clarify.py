"""Offline unit tests for HITL clarification (/api/clarify) and merge guardrails."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from legal.answer.act_catalog import CatalogAct
from legal.answer.clarify import clarify_question, merge_clarifications
from legal.answer.pipeline import AnswerPipeline
from legal.answer.schemas import (
    AnswerPayload,
    AnswerSentence,
    CitationMetadata,
    ClarificationAnswer,
    ClarifyQuestion,
    ClarifyResponse,
    HistoryTurn,
    QueryPlan,
    RetrievedChunk,
)
from legal.api.app import create_app


class _FakeGroqClient:
    def __init__(self, content: str | None = None, exc: Exception | None = None) -> None:
        self._content = content
        self._exc = exc
        self.calls: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._exc is not None:
            raise self._exc
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self._content))]
        )


def test_clarify_runs_boundary_before_llm_and_builds_multiple_choice() -> None:
    fake = _FakeGroqClient(
        json.dumps(
            {
                "questions": [
                    {"question": "Which year was the statute enacted?", "choices": []}
                ]
            }
        )
    )
    # 1. Refused advice question must NOT call Groq
    res_refused = clarify_question("Should I sue my landlord?", client=fake)
    assert res_refused.boundary_notice is not None
    assert res_refused.questions == []
    assert fake.calls == []

    # 2. Multi-candidate Acts produce a multiple-choice question + up to 2 questions
    catalog = [
        CatalogAct(title="Cyber Security Act, 2023", year=2023, status="not_indexed"),
        CatalogAct(title="Digital Security Act, 2018", year=2018, status="repealed"),
    ]
    res_mc = clarify_question("What is the security punishment?", catalog=catalog, client=fake)
    assert len(fake.calls) == 1
    assert fake.calls[0]["model"] == "openai/gpt-oss-20b"
    assert len(res_mc.questions) == 2
    assert res_mc.questions[0].choices == ["Cyber Security Act, 2023", "Digital Security Act, 2018"]


def test_merge_clarifications_guardrails_and_fallback() -> None:
    clars = [
        ClarificationAnswer(q="Which Act?", a="The Explosive Substances Act, 1908"),
        ClarificationAnswer(q="Which section?", a="section 3"),
    ]

    # Invented section rejected -> deterministic fallback
    bad_fake = _FakeGroqClient(
        json.dumps({"merged_query": "What is section 99 of The Explosive Substances Act, 1908?"})
    )
    merged_fb = merge_clarifications("What is the penalty?", clars, client=bad_fake)
    assert merged_fb == "What is the penalty? (context: The Explosive Substances Act, 1908; section 3)"

    # Valid merge accepted
    ok_fake = _FakeGroqClient(
        json.dumps({"merged_query": "What is the penalty under section 3 of The Explosive Substances Act, 1908?"})
    )
    merged_ok = merge_clarifications("What is the penalty?", clars, client=ok_fake)
    assert merged_ok == "What is the penalty under section 3 of The Explosive Substances Act, 1908?"


@pytest.mark.asyncio
async def test_api_clarify_and_ask_with_clarifications_and_repealed_mode() -> None:
    seen_queries: list[str] = []
    meta = CitationMetadata(
        chunk_id="c1",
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
        chunk_id="c1",
        section_id=10,
        act_id=7,
        text="Any person who unlawfully or maliciously causes an explosion.",
        score=0.9,
        metadata=meta,
    )

    class StubRetriever:
        def retrieve(self, plan: QueryPlan, *, limit_per_list: int = 8) -> list[RetrievedChunk]:
            del plan, limit_per_list
            return [chunk]

    class StubLLM:
        def plan_query(self, question: str, history: list[HistoryTurn]) -> QueryPlan:
            del history
            seen_queries.append(question)
            return QueryPlan(standalone_query=question, targets=[], ask_about_repeal=False)

        def generate_answer(
            self,
            question: str,
            chunks: list[RetrievedChunk],
            plan: QueryPlan | None = None,
            *,
            allow_repealed: bool = False,
        ) -> AnswerPayload:
            del question, plan, allow_repealed
            return AnswerPayload(
                sentences=[
                    AnswerSentence(
                        sentence_text="Any person who unlawfully or maliciously causes an explosion.",
                        cited_chunk_ids=[chunks[0].chunk_id],
                    )
                ],
                abstained=False,
            )

    pipeline = AnswerPipeline(retriever=StubRetriever(), llm=StubLLM(), cache=None)
    app = create_app(
        pipeline=pipeline,
        clarify_fn=lambda q: ClarifyResponse(
            questions=[
                ClarifyQuestion(id="q1", question="Which Act?", choices=["Explosive Substances Act"])
            ]
        ),
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_clar = await client.post("/api/clarify", json={"question": "What is the penalty?"})
        assert r_clar.status_code == 200
        assert len(r_clar.json()["questions"]) == 1

        r_ask = await client.post(
            "/api/ask",
            json={
                "question": "What is the penalty?",
                "repealed_mode": "always",
                "clarifications": [{"q": "Which Act?", "a": "The Explosive Substances Act, 1908"}],
            },
        )
        assert r_ask.status_code == 200
        assert "Explosive Substances Act" in seen_queries[0]
        assert '"include_repealed": true' in r_ask.text
