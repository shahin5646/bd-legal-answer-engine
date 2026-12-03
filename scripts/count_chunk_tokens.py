"""Count tokens across the 5,728 sample chunks and extrapolate to ~96,700 chunks.

Usage:
    uv run --offline python scripts/count_chunk_tokens.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import psycopg
import tiktoken

_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root / "src"))

from legal.core.config import Settings  # noqa: E402
from legal.parse.bdlaws import normalize_unicode_nfc  # noqa: E402

FULL_CRAWL_ESTIMATED_CHUNKS = 96_700
TOKENIZER_NAME = "tiktoken/cl100k_base"


def main() -> int:
    env_path = _root / ".env"
    cfg = Settings(_env_file=env_path) if env_path.exists() else Settings()
    enc = tiktoken.get_encoding("cl100k_base")

    with psycopg.connect(cfg.database_url, connect_timeout=3) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT a.language, c.text
                FROM chunks c
                JOIN acts a ON a.id = c.act_id
                """
            )
            rows = cur.fetchall()

    total_chunks = len(rows)
    total_tokens = 0
    by_lang: dict[str, dict[str, int]] = {}
    for lang, text in rows:
        norm = normalize_unicode_nfc(text)
        toks = len(enc.encode(norm))
        total_tokens += toks
        bucket = by_lang.setdefault(lang, {"chunks": 0, "tokens": 0})
        bucket["chunks"] += 1
        bucket["tokens"] += toks

    en_chunks = by_lang.get("en", {}).get("chunks", 0)
    en_tokens = by_lang.get("en", {}).get("tokens", 0)
    en_full_chunks = round(FULL_CRAWL_ESTIMATED_CHUNKS * (en_chunks / total_chunks)) if total_chunks else 0
    en_full_tokens = round(en_tokens * (FULL_CRAWL_ESTIMATED_CHUNKS / total_chunks)) if total_chunks else 0
    print(f"tokenizer={TOKENIZER_NAME}")
    print(f"sample_all_chunks={total_chunks} sample_all_tokens={total_tokens}")
    print(f"sample_en_chunks={en_chunks} sample_en_tokens={en_tokens}")
    print(f"extrapolated_en_chunks={en_full_chunks} extrapolated_en_tokens={en_full_tokens}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
