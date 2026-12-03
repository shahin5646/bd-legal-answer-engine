"""Populate bake-off embedding columns for 5,728 sample chunks via SpendLedger.

Keeps index_versions.status = 'experimental' and sets is_populated = TRUE when done.

Usage:
    uv run --no-sync python scripts/populate_bakeoff_embeddings.py
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any

import psycopg
import tiktoken

_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root / "src"))

from legal.answer.embedders import (  # noqa: E402
    BgeM3Embedder,
    GeminiEmbedder,
    OpenAIEmbedder,
    VoyageEmbedder,
    prepare_embed_text,
)
from legal.core.config import Settings  # noqa: E402
from legal.core.ledger import ModelPrice, SpendLedger  # noqa: E402


def _halfvec_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


def _load_env_map() -> dict[str, str]:
    env_path = _root / ".env"
    out = dict(os.environ)
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            out.setdefault(k.strip(), v.strip())
    return out


def main() -> int:
    env = _load_env_map()
    cfg = Settings(_env_file=_root / ".env") if (_root / ".env").exists() else Settings()

    prices: dict[str, ModelPrice] = {}
    if env.get("GEMINI_EMBED_PRICE_PER_1M"):
        prices["gemini-embedding-001"] = ModelPrice(input_per_1m=float(env["GEMINI_EMBED_PRICE_PER_1M"]))
    if env.get("OPENAI_EMBED_PRICE_PER_1M"):
        prices["text-embedding-3-large"] = ModelPrice(input_per_1m=float(env["OPENAI_EMBED_PRICE_PER_1M"]))
    if env.get("VOYAGE_EMBED_PRICE_PER_1M"):
        prices["voyage-4"] = ModelPrice(input_per_1m=float(env["VOYAGE_EMBED_PRICE_PER_1M"]))

    ledger_path = _root / "logs" / "embedding_spend_ledger.jsonl"
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger = SpendLedger(
        ledger_path,
        prices=prices,
        daily_cap_usd=cfg.daily_spend_cap_usd,
        balance_floor_usd=cfg.spend_floor_usd,
    )

    only_arg = sys.argv[1].lower() if len(sys.argv) > 1 else ""
    candidates: list[dict[str, Any]] = [
        {
            "key": "bge-m3",
            "name": "BAAI/bge-m3",
            "version": "bakeoff_bge_m3_v2_nfc",
            "col": "embedding_bge_m3",
            "ready": True,
            "reason": "local",
            "factory": lambda: BgeM3Embedder(),
            "batch_size": 32,
        },
        {
            "key": "gemini",
            "name": "gemini-embedding-001",
            "version": "bakeoff_gemini_001_v2_nfc",
            "col": "embedding_gemini_001",
            "ready": bool(env.get("GEMINI_API_KEY") and "gemini-embedding-001" in prices),
            "reason": "missing GEMINI_API_KEY or GEMINI_EMBED_PRICE_PER_1M",
            "factory": lambda: GeminiEmbedder(api_key=env["GEMINI_API_KEY"], ledger=ledger),
            "batch_size": 64,
        },
        {
            "key": "openai",
            "name": "text-embedding-3-large",
            "version": "bakeoff_openai_3_large_v2_nfc",
            "col": "embedding_openai_3_large",
            "ready": bool(env.get("OPENAI_API_KEY") and "text-embedding-3-large" in prices),
            "reason": "missing OPENAI_API_KEY or OPENAI_EMBED_PRICE_PER_1M",
            "factory": lambda: OpenAIEmbedder(
                api_key=env["OPENAI_API_KEY"],
                base_url=env.get("OPENAI_BASE_URL") or "https://api.openai.com/v1",
                ledger=ledger,
            ),
            "batch_size": 16,
        },
        {
            "key": "voyage",
            "name": "voyage-4",
            "version": "bakeoff_voyage_4_v2_nfc",
            "col": "embedding_voyage_4",
            "ready": bool(env.get("VOYAGE_API_KEY") and "voyage-4" in prices),
            "reason": "missing VOYAGE_API_KEY or VOYAGE_EMBED_PRICE_PER_1M",
            "factory": lambda: VoyageEmbedder(api_key=env["VOYAGE_API_KEY"], ledger=ledger),
            "batch_size": 64,
        },
    ]
    if only_arg:
        candidates = [c for c in candidates if c["key"] == only_arg]

    with psycopg.connect(cfg.database_url, connect_timeout=5) as conn:
        for cand in candidates:
            name = cand["name"]
            col = cand["col"]
            ver = cand["version"]
            if not cand["ready"]:
                print(f"{name}: skipped ({cand['reason']})")
                continue

            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT c.id, c.text
                    FROM chunks c
                    JOIN acts a ON a.id = c.act_id
                    WHERE a.language = 'en' AND c.{col} IS NULL
                    ORDER BY c.id
                    """
                )
                todo_rows = cur.fetchall()

            if not todo_rows:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE index_versions SET is_populated = TRUE, status = 'experimental' WHERE version = %s",
                        (ver,),
                    )
                conn.commit()
                print(f"{name}: already populated (5728/5728)")
                continue

            embedder = cand["factory"]()
            batch_size = int(cand["batch_size"])
            t0 = time.perf_counter()
            spend_before = ledger.today_spend_usd()
            done = 0
            enc = tiktoken.get_encoding("cl100k_base")

            for start in range(0, len(todo_rows), batch_size):
                batch = todo_rows[start : start + batch_size]
                ids = [r[0] for r in batch]
                texts = []
                for _, raw_t in batch:
                    nt = prepare_embed_text(raw_t)
                    if cand["key"] == "openai":
                        toks = enc.encode(nt)
                        if len(toks) > 8000:
                            nt = enc.decode(toks[:8000])
                    texts.append(nt)
                vecs = embedder.embed_documents(texts)
                with conn.cursor() as cur:
                    for cid, vec in zip(ids, vecs, strict=True):
                        cur.execute(
                            f"UPDATE chunks SET {col} = %s::halfvec WHERE id = %s",
                            (_halfvec_literal(vec), cid),
                        )
                conn.commit()
                done += len(batch)
                if done % 640 == 0 or done == len(todo_rows):
                    print(f"  {name}: embedded {done}/{len(todo_rows)} ({time.perf_counter() - t0:.1f}s)")

            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE index_versions SET is_populated = TRUE, status = 'experimental' WHERE version = %s",
                    (ver,),
                )
            conn.commit()
            elapsed = time.perf_counter() - t0
            spend_after = ledger.today_spend_usd()
            print(
                f"{name}: populated={done} elapsed={elapsed:.1f}s spend_usd={spend_after - spend_before:.6f}"
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
