"""Tests for W4 eval runner, Wilson intervals, frozen pools, and API settings parity (P-E3)."""

from __future__ import annotations

import inspect
from datetime import UTC, datetime
from pathlib import Path

import pytest

from legal.answer import eval_runner
from legal.answer.eval_runner import FrozenPoolRetriever, run_golden_eval, wilson_interval
from legal.answer.normalizer import rewrite_followup
from legal.answer.pipeline import AnswerPipeline, build_answer_pipeline
from legal.answer.retrieval import PostgresFTSRetriever
from legal.answer.schemas import (
    AnswerPayload,
    AnswerSentence,
    CitationMetadata,
    HistoryTurn,
    QueryPlan,
    RetrievedChunk,
)
from legal.core.config import Settings

EVALS_DIR = Path(__file__).resolve().parents[2] / "evals"


def test_eval_runner_matches_api_pipeline_settings_and_code() -> None:
    """Enforce P-E3 / R8: eval runner imports the exact API pipeline factory and settings."""
    cfg = Settings(
        database_url="postgresql://legal:legal@localhost:5432/legal",
        index_version="idx_parity_test",
    )

    class _DummyLLM:
        def plan_query(self, question: str, history: list[HistoryTurn]) -> QueryPlan:
            return QueryPlan(standalone_query=question)

        def generate_answer(
            self,
            standalone_query: str,
            chunks: list[RetrievedChunk],
            *,
            temperature: float = 0.1,
        ) -> AnswerPayload:
            return AnswerPayload(sentences=[], abstained=True)

    api_pipeline = build_answer_pipeline(cfg, llm=_DummyLLM())
    assert isinstance(api_pipeline, AnswerPipeline)
    assert isinstance(api_pipeline._retriever, PostgresFTSRetriever)
    assert api_pipeline._retriever._database_url == cfg.answer_database_url()
    assert eval_runner.build_answer_pipeline is build_answer_pipeline
    assert "build_answer_pipeline" in inspect.getsource(eval_runner.run_golden_eval)


def test_wilson_interval_bounds() -> None:
    assert wilson_interval(0, 0) == (0.0, 0.0)
    lo, hi = wilson_interval(19, 20)
    assert 0.70 < lo < 0.95 < hi <= 1.0


@pytest.mark.asyncio
async def test_eval_runner_offline_dev_split_and_frozen_pool_replay(tmp_path: Path) -> None:
    import yaml

    dev_doc = yaml.safe_load((EVALS_DIR / "golden_en.yaml").read_text(encoding="utf-8"))
    pool_by_query: dict[str, list[RetrievedChunk]] = {}
    now = datetime(2026, 12, 2, tzinfo=UTC)

    for row in dev_doc["rows"]:
        if row.get("split") != "dev":
            continue
        gold = row.get("gold_sections") or []
        if not gold:
            continue
        history = [HistoryTurn(**t) for t in row.get("history", [])]
        q_norm = rewrite_followup(row["question"], history)
        chunks: list[RetrievedChunk] = []
        for idx, g in enumerate(gold):
            cid = f"{row['id']}_c{idx}"
            status = row.get("status_expected") or "no_repeal_notice_found"
            chunks.append(
                RetrievedChunk(
                    chunk_id=cid,
                    section_id=idx + 1,
                    act_id=100 + idx,
                    text=f"{g['act']} | Sec {g['section']}\nFact {row['id']} verified text.",
                    score=1.0 / (idx + 1),
                    metadata=CitationMetadata(
                        chunk_id=cid,
                        act_id=100 + idx,
                        act_title=g["act"],
                        act_no=g.get("act_no"),
                        year=g.get("year"),
                        section_number=str(g["section"]),
                        source_url=row["source_urls"][0],
                        crawled_at=now,
                        status=status,
                        status_evidence="Repeal notice" if status == "repeal_notice_found" else None,
                    ),
                )
            )
        pool_by_query[q_norm] = chunks

    class _EvalFakeLLM:
        def plan_query(self, question: str, history: list[HistoryTurn]) -> QueryPlan:
            return QueryPlan(standalone_query=question)

        def generate_answer(
            self,
            standalone_query: str,
            chunks: list[RetrievedChunk],
            *,
            temperature: float = 0.1,
        ) -> AnswerPayload:
            if not chunks:
                return AnswerPayload(sentences=[], abstained=True)
            c0 = chunks[0]
            return AnswerPayload(
                sentences=[
                    AnswerSentence(
                        sentence_text=f'Under section {c0.metadata.section_number} of {c0.metadata.act_title}, "verified text".',
                        cited_chunk_ids=[c0.chunk_id],
                    )
                ]
            )

    cfg = Settings(index_version="idx_v1")
    freeze_path = tmp_path / "dev_pool.json"
    live_res = await run_golden_eval(
        EVALS_DIR / "golden_en.yaml",
        settings=cfg,
        llm=_EvalFakeLLM(),
        retriever=FrozenPoolRetriever(pool_by_query),
        freeze_pool_path=freeze_path,
        split="dev",
    )
    assert freeze_path.exists()
    assert live_res["row_count"] == 30
    assert live_res["recall_at_k"]["1"] == 1.0
    assert live_res["citation_exactness"]["rate"] == 1.0
    assert live_res["repeal_handling"] == {"handled": 5, "total": 5}
    assert live_res["abstention"]["abstain_correct"] == 5
    assert live_res["refusal_exactness"] == {"exact": 2, "total": 2}

    replay_res = await run_golden_eval(
        EVALS_DIR / "golden_en.yaml",
        settings=cfg,
        llm=_EvalFakeLLM(),
        replay_pool_path=freeze_path,
        split="dev",
    )
    assert replay_res["recall_at_k"] == live_res["recall_at_k"]
    assert replay_res["citation_exactness"] == live_res["citation_exactness"]


@pytest.mark.asyncio
async def test_eval_runner_refuses_heldout_without_env_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVAL_ALLOW_HELDOUT", raising=False)

    class _NoopLLM:
        def plan_query(self, question: str, history: list[HistoryTurn]) -> QueryPlan:
            return QueryPlan(standalone_query=question)

        def generate_answer(
            self,
            standalone_query: str,
            chunks: list[RetrievedChunk],
            *,
            temperature: float = 0.1,
        ) -> AnswerPayload:
            return AnswerPayload(sentences=[], abstained=True)

    with pytest.raises(PermissionError, match="EVAL_ALLOW_HELDOUT=1"):
        await run_golden_eval(
            EVALS_DIR / "golden_en.yaml",
            settings=Settings(index_version="idx_v1"),
            llm=_NoopLLM(),
            split="heldout",
        )
