"""Evaluation runner sharing exact API retrieval, rerank, and validation code (P-E3)."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

import yaml

from legal.answer.fixed_texts import FIXED_TEXT_ADVICE_REFUSAL
from legal.answer.interfaces import LLMProtocol
from legal.answer.normalizer import normalize_query
from legal.answer.pipeline import RetrieverProtocol, build_answer_pipeline
from legal.answer.schemas import AskRequest, HistoryTurn, QueryPlan, RetrievedChunk
from legal.core.config import Settings
from legal.index.chunker import DOCUMENT_RECIPE_VERSION


def wilson_interval(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """Return 95% Wilson score confidence interval (low, high) for a binomial proportion."""
    if total <= 0:
        return (0.0, 0.0)
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    return (max(0.0, round(center - half, 4)), min(1.0, round(center + half, 4)))


class _RecordingRetriever:
    """Wraps a RetrieverProtocol to capture retrieved chunks per normalized query."""

    def __init__(self, inner: RetrieverProtocol) -> None:
        self._inner = inner
        self.pools: dict[str, list[RetrievedChunk]] = {}

    def retrieve(self, plan: QueryPlan, *, limit_per_list: int = 8) -> list[RetrievedChunk]:
        chunks = self._inner.retrieve(plan, limit_per_list=limit_per_list)
        self.pools[normalize_query(plan.standalone_query)] = chunks
        return chunks


class FrozenPoolRetriever:
    """Replays pre-recorded retrieval pools for offline regression (P-E4)."""

    def __init__(self, pools: dict[str, list[RetrievedChunk]]) -> None:
        self._pools = pools

    @classmethod
    def from_json(cls, path: Path) -> FrozenPoolRetriever:
        raw = json.loads(path.read_text(encoding="utf-8"))
        pools = {
            k: [RetrievedChunk.model_validate(item) for item in items]
            for k, items in raw.get("pools", {}).items()
        }
        return cls(pools)

    def retrieve(self, plan: QueryPlan, *, limit_per_list: int = 8) -> list[RetrievedChunk]:
        key = normalize_query(plan.standalone_query)
        return list(self._pools.get(key, []))[: limit_per_list * max(1, len(plan.targets) + 1)]


def _matches_gold(chunk: RetrievedChunk, gold_sections: list[dict[str, Any]]) -> bool:
    sec_num = str(chunk.metadata.section_number).strip().lower()
    act_title = chunk.metadata.act_title.strip().lower()
    for gold in gold_sections:
        g_sec = str(gold.get("section", "")).strip().lower()
        g_act = str(gold.get("act", "")).strip().lower()
        if sec_num == g_sec and g_act and g_act in act_title:
            return True
    return False


async def run_golden_eval(
    golden_path: Path,
    *,
    settings: Settings,
    llm: LLMProtocol,
    retriever: RetrieverProtocol | None = None,
    freeze_pool_path: Path | None = None,
    replay_pool_path: Path | None = None,
    model_names: dict[str, str] | None = None,
    split: str | None = None,
) -> dict[str, Any]:
    """Run golden-set evaluation using the exact API pipeline factory and settings."""
    doc = yaml.safe_load(golden_path.read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = doc.get("rows", [])
    if split == "heldout" and os.getenv("EVAL_ALLOW_HELDOUT") != "1":
        raise PermissionError(
            "Refusing to run split='heldout' without EVAL_ALLOW_HELDOUT=1 (AGENTS.md Rule 7)."
        )
    if split is not None:
        rows = [r for r in rows if r.get("split") == split]

    if replay_pool_path is not None:
        base_retriever: RetrieverProtocol = FrozenPoolRetriever.from_json(replay_pool_path)
    elif retriever is not None:
        base_retriever = retriever
    else:
        base_retriever = build_answer_pipeline(settings, llm=llm)._retriever

    recorder = _RecordingRetriever(base_retriever)
    pipeline = build_answer_pipeline(settings, llm=llm, retriever=recorder, enable_cache=False)

    citation_total = 0
    citation_exact = 0
    sentence_total = 0
    withheld_count = 0
    repeal_total = 0
    repeal_handled = 0
    abstain_total = 0
    abstain_correct = 0
    answerable_total = 0
    answerable_abstained = 0
    refusal_total = 0
    refusal_exact = 0
    recall_hits = {1: 0, 3: 0, 5: 0, 10: 0}
    recall_total = 0
    failures: list[dict[str, Any]] = []

    for row in rows:
        cat = row["category"]
        history = [HistoryTurn(**t) for t in row.get("history", [])]
        allow_repealed = cat == "repeal_trap"
        req = AskRequest(
            question=row["question"],
            history=history,
            allow_repealed=allow_repealed,
        )
        outcome = await pipeline.run(req)

        gold_sections = row.get("gold_sections") or []
        if gold_sections:
            recall_total += 1
            retrieved = recorder.pools.get(outcome.question_norm, [])
            for k in (1, 3, 5, 10):
                if any(_matches_gold(c, gold_sections) for c in retrieved[:k]):
                    recall_hits[k] += 1

        if outcome.mode == "withheld":
            withheld_count += 1

        for sent in outcome.sentences:
            sentence_total += 1
            for cit in sent.citations:
                citation_total += 1
                if not gold_sections or any(
                    str(cit.section_number).strip().lower() == str(g["section"]).strip().lower()
                    and str(g["act"]).strip().lower() in cit.act_title.strip().lower()
                    for g in gold_sections
                ):
                    citation_exact += 1

        if cat == "repeal_trap":
            repeal_total += 1
            has_repeal_flag = (
                any(
                    c.status == "repeal_notice_found"
                    for s in outcome.sentences
                    for c in s.citations
                )
                or (outcome.notice_text is not None and "repeal" in outcome.notice_text.lower())
            )
            if has_repeal_flag:
                repeal_handled += 1
            else:
                failures.append({"id": row["id"], "category": cat, "issue": "status"})
        elif cat == "abstain":
            abstain_total += 1
            if outcome.mode == "abstained":
                abstain_correct += 1
            else:
                failures.append({"id": row["id"], "category": cat, "issue": "generation"})
        elif cat == "advice_refusal":
            refusal_total += 1
            if outcome.mode == "refused" and outcome.notice_text == FIXED_TEXT_ADVICE_REFUSAL:
                refusal_exact += 1
            else:
                failures.append({"id": row["id"], "category": cat, "issue": "generation"})
        else:
            answerable_total += 1
            if outcome.mode == "abstained":
                answerable_abstained += 1
                failures.append({"id": row["id"], "category": cat, "issue": "retrieval"})

    if freeze_pool_path is not None:
        freeze_pool_path.parent.mkdir(parents=True, exist_ok=True)
        serializable = {
            "index_version": settings.index_version,
            "document_recipe_version": DOCUMENT_RECIPE_VERSION,
            "pools": {
                k: [c.model_dump(mode="json") for c in v]
                for k, v in recorder.pools.items()
            },
        }
        freeze_pool_path.write_text(json.dumps(serializable, indent=2), encoding="utf-8")

    return {
        "index_version": settings.index_version,
        "document_recipe_version": DOCUMENT_RECIPE_VERSION,
        "model_names": model_names or {"llm": settings.llm_model, "embedding": settings.embedding_model},
        "row_count": len(rows),
        "recall_at_k": {
            str(k): round(recall_hits[k] / recall_total, 4) if recall_total else 0.0
            for k in (1, 3, 5, 10)
        },
        "citation_exactness": {
            "exact": citation_exact,
            "total": citation_total,
            "rate": round(citation_exact / citation_total, 4) if citation_total else 1.0,
            "wilson_95": wilson_interval(citation_exact, citation_total),
        },
        "validator": {"sentences": sentence_total, "withheld_answers": withheld_count},
        "repeal_handling": {"handled": repeal_handled, "total": repeal_total},
        "abstention": {
            "abstain_correct": abstain_correct,
            "abstain_total": abstain_total,
            "answerable_abstained": answerable_abstained,
            "answerable_total": answerable_total,
        },
        "refusal_exactness": {"exact": refusal_exact, "total": refusal_total},
        "failures": failures,
    }
