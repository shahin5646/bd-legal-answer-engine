"""Evaluate production HybridRetriever (fts, dense, rrf) on the 30 DEV rows with Wilson intervals & p50/p95 latency.

Usage:
    uv run --no-sync python scripts/eval_embeddings_dev.py
"""

from __future__ import annotations

import math
import os
import sys
import time
from pathlib import Path
from typing import Any

import yaml

_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root / "src"))

from legal.answer.embedders import OpenAIEmbedder  # noqa: E402
from legal.answer.normalizer import extract_query_targets, rewrite_followup  # noqa: E402
from legal.answer.retrieval import HybridRetriever  # noqa: E402
from legal.answer.schemas import HistoryTurn, QueryPlan, RetrievedChunk  # noqa: E402
from legal.core.config import Settings  # noqa: E402
from legal.core.ledger import ModelPrice, SpendLedger  # noqa: E402


def wilson_interval(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Return 95% Wilson score interval (low, high)."""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, math.ceil((pct / 100.0) * len(s)) - 1))
    return s[idx]


def _is_hit(chunks: list[RetrievedChunk], gold_sections: list[dict[str, Any]], k: int) -> bool:
    gold_pairs = {(int(gs["act_id"]), str(gs["section"])) for gs in gold_sections}
    top_pairs = {(c.act_id, str(c.metadata.section_number)) for c in chunks[:k]}
    return bool(gold_pairs & top_pairs)


def main() -> int:
    if os.environ.get("EVAL_ALLOW_HELDOUT") == "1":
        raise RuntimeError("Refusing: EVAL_ALLOW_HELDOUT must stay unset during DEV bake-off.")

    data = yaml.safe_load((_root / "evals" / "golden_en.yaml").read_text(encoding="utf-8"))
    dev_rows = [
        r for r in data["rows"] if r.get("split") == "dev" and (r.get("gold_sections") or [])
    ]
    all_dev_count = sum(1 for r in data["rows"] if r.get("split") == "dev")

    env_path = _root / ".env"
    cfg = Settings(_env_file=env_path) if env_path.exists() else Settings()
    langs = cfg.answer_language_list()

    env_map = dict(os.environ)
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                env_map.setdefault(k.strip(), v.strip())

    prices = {}
    if env_map.get("OPENAI_EMBED_PRICE_PER_1M"):
        prices["text-embedding-3-large"] = ModelPrice(
            input_per_1m=float(env_map["OPENAI_EMBED_PRICE_PER_1M"])
        )
    ledger = SpendLedger(
        _root / cfg.spend_ledger_path,
        prices=prices,
        daily_cap_usd=float(env_map.get("DAILY_SPEND_CAP_USD", cfg.daily_spend_cap_usd)),
        balance_floor_usd=cfg.spend_floor_usd,
    )
    embedder = OpenAIEmbedder(
        api_key=env_map.get("OPENAI_API_KEY", ""),
        base_url=env_map.get("OPENAI_BASE_URL") or "https://api.openai.com/v1",
        ledger=ledger,
    )

    print(f"DEV rows total={all_dev_count}, cited_for_recall={len(dev_rows)}, languages={langs} (heldout untouched)")
    n = len(dev_rows)
    for mode in ("fts", "dense", "rrf"):
        retriever = HybridRetriever(
            cfg.database_url,
            languages=langs,
            retrieval_mode=mode,
            embedder=embedder if mode in {"dense", "rrf"} else None,
        )
        hits = {1: 0, 3: 0, 5: 0, 10: 0}
        missed_10: list[str] = []
        lat_ms: list[float] = []
        for row in dev_rows:
            history = [HistoryTurn(**t) for t in (row.get("history") or [])]
            standalone = rewrite_followup(row["question"], history)
            plan = QueryPlan(
                standalone_query=standalone,
                targets=extract_query_targets(standalone),
                language="en",
            )
            t0 = time.perf_counter()
            res = retriever.retrieve(plan, limit_per_list=10)
            lat_ms.append((time.perf_counter() - t0) * 1000.0)
            for k in (1, 3, 5, 10):
                if _is_hit(res, row["gold_sections"], k):
                    hits[k] += 1
            if not _is_hit(res, row["gold_sections"], 10):
                missed_10.append(row["id"])

        p50 = _percentile(lat_ms, 50)
        p95 = _percentile(lat_ms, 95)
        print(
            f"mode={mode} ({sum(lat_ms)/1000.0:.2f}s, p50={p50:.1f}ms, p95={p95:.1f}ms, missed_at_10={missed_10}):"
        )
        for k in (1, 3, 5, 10):
            lo, hi = wilson_interval(hits[k], n)
            print(f"  recall@{k}: {hits[k]}/{n} = {hits[k]/n:.3f} (95% Wilson [{lo:.3f}, {hi:.3f}])")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
