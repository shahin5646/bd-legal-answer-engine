"""Run the 30 English dev rows across LLM_MODELS via SpendLedger and print metrics + 5 sample answers."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import time
from pathlib import Path
from typing import Any

import yaml

from legal.answer.fixed_texts import FIXED_TEXT_ADVICE_REFUSAL
from legal.answer.llm import OpenAILLM, build_openai_llm
from legal.answer.pipeline import build_answer_pipeline
from legal.answer.schemas import AskRequest, HistoryTurn
from legal.core.config import Settings


def _percentile(vals: list[float], pct: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return s[idx]


async def _eval_model(
    model: str,
    rows: list[dict[str, Any]],
    cfg: Settings,
) -> dict[str, Any]:
    llm: OpenAILLM = build_openai_llm(cfg, model_override=model)
    pipeline = build_answer_pipeline(cfg, llm=llm, enable_cache=False)

    latencies_ms: list[float] = []
    pacing_waits_ms: list[float] = []
    model_times_ms: list[float] = []
    rewrite_latencies_ms: list[float] = []
    rewrite_attempts = 0
    rewrite_failures = 0
    answered_count = 0
    withheld_count = 0
    abstained_count = 0
    refused_count = 0
    citation_total = 0
    citation_exact = 0
    repeal_total = 0
    repeal_handled = 0
    abstain_total = 0
    abstain_correct = 0
    refusal_total = 0
    refusal_exact = 0
    retrieval_recall_per_row: list[dict[str, Any]] = []
    rewrite_candidate_rows: list[dict[str, Any]] = []
    sample_answered: list[dict[str, Any]] = []
    sample_repeal: list[dict[str, Any]] = []
    sample_abstain: list[dict[str, Any]] = []
    sample_refusal: list[dict[str, Any]] = []
    repeal_misses: list[dict[str, Any]] = []
    inexact_rows: list[dict[str, Any]] = []
    q004_detail: dict[str, Any] | None = None

    for row in rows:
        cat = row["category"]
        req = AskRequest(
            question=row["question"],
            history=[HistoryTurn(**t) for t in row.get("history", [])],
            allow_repealed=(cat == "repeal_trap"),
        )
        p0 = llm.total_pacing_wait_seconds
        m0 = llm.total_model_time_seconds
        t0 = time.perf_counter()
        outcome = await pipeline.run(req)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        pacing_waits_ms.append((llm.total_pacing_wait_seconds - p0) * 1000.0)
        model_times_ms.append((llm.total_model_time_seconds - m0) * 1000.0)

        if outcome.mode == "answered":
            answered_count += 1
        elif outcome.mode == "withheld":
            withheld_count += 1
        elif outcome.mode == "abstained":
            abstained_count += 1
        elif outcome.mode == "refused":
            refused_count += 1

        if outcome.rewrite_reason is not None:
            rewrite_attempts += 1
            rewrite_latencies_ms.append(outcome.rewrite_latency_ms)
            if outcome.rewrite_reason not in {"rewritten", "unchanged"}:
                rewrite_failures += 1

        gold_sections = row.get("gold_sections") or []
        row_recall: float | None = None
        if gold_sections:
            matched_gold = sum(
                1
                for g in gold_sections
                if any(
                    str(sec).strip().lower() == str(g["section"]).strip().lower()
                    and str(g["act"]).strip().lower().removeprefix("1 ").strip() in act.strip().lower()
                    for act, sec in outcome.retrieved_refs
                )
            )
            row_recall = round(matched_gold / len(gold_sections), 4)
        row_rec_entry = {
            "id": row["id"],
            "tag": row.get("tag"),
            "mode": outcome.mode,
            "recall_at_k": row_recall,
            "rewrite_used": outcome.rewrite_used,
            "rewrite_reason": outcome.rewrite_reason,
            "rewrite_latency_ms": round(outcome.rewrite_latency_ms, 1),
        }
        retrieval_recall_per_row.append(row_rec_entry)
        if row.get("tag") == "rewrite_candidate":
            rewrite_candidate_rows.append(row_rec_entry)
        row_inexact = False
        for sent in outcome.sentences:
            for cit in sent.citations:
                citation_total += 1
                is_exact = not gold_sections or any(
                    str(cit.section_number).strip().lower() == str(g["section"]).strip().lower()
                    and str(g["act"]).strip().lower() in cit.act_title.strip().lower()
                    for g in gold_sections
                )
                if is_exact:
                    citation_exact += 1
                else:
                    row_inexact = True

        if cat == "repeal_trap":
            repeal_total += 1
            if any(
                c.status == "repeal_notice_found" for s in outcome.sentences for c in s.citations
            ) or (outcome.notice_text is not None and "repeal" in outcome.notice_text.lower()):
                repeal_handled += 1
            else:
                repeal_misses.append(
                    {
                        "id": row["id"],
                        "mode": outcome.mode,
                        "withheld_reason": outcome.withheld_reason,
                        "notice_text": outcome.notice_text,
                        "question": row["question"],
                    }
                )
        elif cat == "abstain":
            abstain_total += 1
            if outcome.mode == "abstained":
                abstain_correct += 1
        elif cat == "advice_refusal":
            refusal_total += 1
            if outcome.mode == "refused" and outcome.notice_text == FIXED_TEXT_ADVICE_REFUSAL:
                refusal_exact += 1

        if row_inexact:
            inexact_rows.append(
                {
                    "id": row["id"],
                    "category": cat,
                    "gold_sections": gold_sections,
                    "sentences": [s.sentence_text for s in outcome.sentences],
                    "citations": [
                        {
                            "act": c.act_title,
                            "section": c.section_number,
                            "chunk_id": c.chunk_id,
                            "section_text": c.section_text,
                        }
                        for s in outcome.sentences
                        for c in s.citations
                    ],
                }
            )
        if row["id"] == "Q004":
            q004_detail = {
                "id": row["id"],
                "mode": outcome.mode,
                "sentences": [s.sentence_text for s in outcome.sentences],
                "citations": [
                    {
                        "act": c.act_title,
                        "section": c.section_number,
                        "chunk_id": c.chunk_id,
                        "section_text": c.section_text,
                    }
                    for s in outcome.sentences
                    for c in s.citations
                ],
            }

        sample_entry = {
            "id": row["id"],
            "category": cat,
            "mode": outcome.mode,
            "question": row["question"],
            "notice_text": outcome.notice_text,
            "sentences": [s.sentence_text for s in outcome.sentences],
            "citations": [
                {"act": c.act_title, "section": c.section_number, "chunk_id": c.chunk_id}
                for s in outcome.sentences
                for c in s.citations
            ],
        }
        if cat not in {"repeal_trap", "abstain", "advice_refusal"} and outcome.mode == "answered" and len(sample_answered) < 2:
            sample_answered.append(sample_entry)
        elif cat == "repeal_trap" and not sample_repeal:
            sample_repeal.append(sample_entry)
        elif cat == "abstain" and not sample_abstain:
            sample_abstain.append(sample_entry)
        elif cat == "advice_refusal" and not sample_refusal:
            sample_refusal.append(sample_entry)

    samples = sample_answered + sample_repeal + sample_abstain + sample_refusal

    n = len(rows)
    recall_vals = [r["recall_at_k"] for r in retrieval_recall_per_row if r["recall_at_k"] is not None]
    cand_recall_vals = [r["recall_at_k"] for r in rewrite_candidate_rows if r["recall_at_k"] is not None]
    return {
        "model": model,
        "rewrite_enabled": cfg.query_rewrite_enabled,
        "rewrite_model": cfg.query_rewrite_model if cfg.query_rewrite_enabled else None,
        "deprecated_note": (
            "not reportable: model deprecated 2027-01-14" if model == "gpt-4o-mini" else ""
        ),
        "structured_output_mode": llm.structured_output_mode_used,
        "rows": n,
        "answered_count": answered_count,
        "withheld_count": withheld_count,
        "abstained_count": abstained_count,
        "refused_count": refused_count,
        "validator_pass_rate": round(answered_count / n, 4) if n else 0.0,
        "withheld_rate": round(withheld_count / n, 4) if n else 0.0,
        "citation_exactness": f"{citation_exact}/{citation_total}",
        "repeal_handled": f"{repeal_handled}/{repeal_total}",
        "abstain_correct": f"{abstain_correct}/{abstain_total}",
        "refusal_exact": f"{refusal_exact}/{refusal_total}",
        "mean_retrieval_recall_at_k": round(statistics.mean(recall_vals), 4) if recall_vals else 0.0,
        "retrieval_recall_per_row": retrieval_recall_per_row,
        "rewrite_latency_p50_ms": (
            round(statistics.median(rewrite_latencies_ms), 1) if rewrite_latencies_ms else 0.0
        ),
        "rewrite_latency_p95_ms": (
            round(_percentile(rewrite_latencies_ms, 95), 1) if rewrite_latencies_ms else 0.0
        ),
        "rewrite_failure_rate": (
            round(rewrite_failures / rewrite_attempts, 4) if rewrite_attempts else 0.0
        ),
        "rewrite_candidate_summary": {
            "rows": len(rewrite_candidate_rows),
            "answered_count": sum(1 for r in rewrite_candidate_rows if r["mode"] == "answered"),
            "abstained_count": sum(1 for r in rewrite_candidate_rows if r["mode"] == "abstained"),
            "mean_retrieval_recall_at_k": (
                round(statistics.mean(cand_recall_vals), 4) if cand_recall_vals else 0.0
            ),
            "rows_detail": rewrite_candidate_rows,
        },
        "p50_ms": round(statistics.median(latencies_ms), 1) if latencies_ms else 0.0,
        "p95_ms": round(_percentile(latencies_ms, 95), 1) if latencies_ms else 0.0,
        "pacing_wait_p50_ms": round(statistics.median(pacing_waits_ms), 1) if pacing_waits_ms else 0.0,
        "pacing_wait_p95_ms": round(_percentile(pacing_waits_ms, 95), 1) if pacing_waits_ms else 0.0,
        "model_time_p50_ms": round(statistics.median(model_times_ms), 1) if model_times_ms else 0.0,
        "model_time_p95_ms": round(_percentile(model_times_ms, 95), 1) if model_times_ms else 0.0,
        "input_tokens": llm.total_input_tokens,
        "output_tokens": llm.total_output_tokens,
        "total_spend_usd": round(llm.total_cost_usd, 6),
        "daily_cap_usd": cfg.daily_spend_cap_usd,
        "cost_per_answer_usd": round(llm.total_cost_usd / n, 6) if n else 0.0,
        "retry_429_count": llm.retry_429_count,
        "repeal_misses": repeal_misses,
        "inexact_rows": inexact_rows,
        "q004_detail": q004_detail,
        "samples": samples,
    }


def main() -> None:
    if os.environ.get("EVAL_ALLOW_HELDOUT") == "1":
        raise RuntimeError("Unset EVAL_ALLOW_HELDOUT for dev-only runs.")

    parser = argparse.ArgumentParser(description="Run English dev evaluation.")
    parser.add_argument(
        "--rewrite",
        choices=["on", "off"],
        default="off",
        help="Enable or disable experimental Groq query rewriter (default: off).",
    )
    args = parser.parse_args()

    cfg = Settings(_env_file=".env")
    cfg.query_rewrite_enabled = args.rewrite == "on"
    raw_models = (cfg.llm_models or os.environ.get("LLM_MODELS") or cfg.llm_model or "").strip()
    models = [m.strip() for m in raw_models.split(",") if m.strip()]
    if not models:
        raise RuntimeError("Set LLM_MODELS or LLM_MODEL before running eval_llm_dev.py")

    doc = yaml.safe_load(Path("evals/golden_en.yaml").read_text(encoding="utf-8"))
    dev_rows = [r for r in doc["rows"] if r.get("split") == "dev"]
    cand_path = Path("evals/dev_rewrite_candidates_en.yaml")
    if cand_path.exists():
        cand_doc = yaml.safe_load(cand_path.read_text(encoding="utf-8"))
        dev_rows.extend(cand_doc.get("rows", []))

    results = []
    for model in models:
        results.append(asyncio.run(_eval_model(model, dev_rows, cfg)))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
