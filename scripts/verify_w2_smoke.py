"""Verify repeal flags on 20 smoke Acts and run 10 FTS-only smoke queries.

Usage:
    uv run python scripts/verify_w2_smoke.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import psycopg
from bs4 import BeautifulSoup

_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root / "src"))

from legal.core.config import Settings  # noqa: E402

RAW_DIR = _root / "data" / "raw"

SMOKE_QUERIES = [
    # English queries (5)
    "contract agreement consideration",
    "special marriage",
    "court jurisdiction",
    "penalty punishment",
    "company registration",
    # Bangla queries (5)
    "আদালত বিচার",
    "দণ্ড অর্থদণ্ড",
    "বিশ্ববিদ্যালয় উপাচার্য",
    "শ্রম আইন শ্রমিক",
    "রহিত",
]


def verify_20_acts(cur: psycopg.Cursor) -> None:
    cur.execute(
        """
        (
            SELECT source_url, title, language, status, status_evidence, repealed_by
            FROM acts
            WHERE status = 'repeal_notice_found'
            ORDER BY (repealed_by IS NOT NULL), id
            LIMIT 10
        )
        UNION ALL
        (
            SELECT source_url, title, language, status, status_evidence, repealed_by
            FROM acts
            WHERE status = 'no_repeal_notice_found'
            ORDER BY id
            LIMIT 10
        )
        """
    )
    rows = cur.fetchall()
    print(f"=== REPEAL STATUS VERIFICATION ({len(rows)} ACTS) ===")
    mismatches = 0
    for url, title, lang, db_status, evidence, repealed_by in rows:
        filename = url.rsplit("/", 1)[-1]
        raw_html = (RAW_DIR / filename).read_bytes().decode("utf-16")
        soup = BeautifulSoup(raw_html, "html.parser")
        banners = [
            " ".join(el.get_text(" ", strip=True).split())
            for el in soup.select("section.bt-act-repealed")
            if el.get_text(strip=True)
        ]
        raw_has_banner = len(banners) > 0
        expected_status = "repeal_notice_found" if raw_has_banner else "no_repeal_notice_found"
        status_ok = db_status == expected_status
        evidence_ok = (not raw_has_banner and evidence is None) or (
            raw_has_banner and evidence == banners[0]
        )
        if not (status_ok and evidence_ok):
            mismatches += 1
        verdict = "PASS" if (status_ok and evidence_ok) else "FAIL"
        print(
            f"  [{verdict}] {filename} ({lang}) | {title[:45]} | "
            f"status={db_status} | raw_banner={raw_has_banner} | repealed_by={repealed_by}"
        )
    print(f"Verification result: {len(rows) - mismatches} of {len(rows)} matched raw HTML.")


def run_10_fts_queries(cur: psycopg.Cursor) -> None:
    print("\n=== 10 FTS-ONLY SMOKE QUERIES ('simple' config) ===")
    for idx, query in enumerate(SMOKE_QUERIES, start=1):
        cur.execute(
            """
            SELECT a.title, a.status, s.number, s.heading,
                   ts_rank(c.fts, plainto_tsquery('simple', %s)) AS rank
            FROM chunks c
            JOIN sections s ON s.id = c.section_id
            JOIN acts a ON a.id = c.act_id
            WHERE c.fts @@ plainto_tsquery('simple', %s)
            ORDER BY rank DESC, c.id
            LIMIT 3
            """,
            (query, query),
        )
        hits = cur.fetchall()
        print(f"  Q{idx}: {query!r} -> {len(hits)} top hits shown")
        for title, status, sec_no, heading, rank in hits:
            hd = f" ({heading[:40]})" if heading else ""
            print(f"      - {title[:45]} [Sec {sec_no}{hd}] | {status} | rank={rank:.4f}")


def verify_10_bangla_acts(cur: psycopg.Cursor) -> None:
    cur.execute(
        """
        (
            SELECT source_url, title, language, status, status_evidence, repealed_by
            FROM acts
            WHERE language = 'bn' AND status = 'repeal_notice_found'
            ORDER BY id
            LIMIT 5
        )
        UNION ALL
        (
            SELECT source_url, title, language, status, status_evidence, repealed_by
            FROM acts
            WHERE language = 'bn' AND status = 'no_repeal_notice_found'
            ORDER BY id
            LIMIT 5
        )
        """
    )
    rows = cur.fetchall()
    print(f"\n=== BANGLA REPEAL STATUS VERIFICATION ({len(rows)} ACTS) ===")
    mismatches = 0
    for url, title, _lang, db_status, evidence, repealed_by in rows:
        filename = url.rsplit("/", 1)[-1]
        raw_html = (RAW_DIR / filename).read_bytes().decode("utf-16")
        soup = BeautifulSoup(raw_html, "html.parser")
        banners = [
            " ".join(el.get_text(" ", strip=True).split())
            for el in soup.select("section.bt-act-repealed")
            if el.get_text(strip=True)
        ]
        raw_has_banner = len(banners) > 0
        expected_status = "repeal_notice_found" if raw_has_banner else "no_repeal_notice_found"
        if db_status != expected_status or (raw_has_banner and evidence != banners[0]):
            mismatches += 1
        banner_text = banners[0] if banners else None
        print(
            f"  {filename} | {title} | status={db_status} | "
            f"raw_banner={raw_has_banner} | repealed_by={repealed_by} | banner={banner_text!r}"
        )
    print(f"Bangla verification result: {len(rows) - mismatches} of {len(rows)} matched raw HTML.")


def list_all_23_banners(cur: psycopg.Cursor) -> None:
    cur.execute(
        """
        SELECT source_url, repealed_by, status_evidence
        FROM acts
        WHERE status = 'repeal_notice_found'
        ORDER BY id
        """
    )
    rows = cur.fetchall()
    print(f"\n=== ALL {len(rows)} REPEAL BANNERS ===")
    for idx, (url, repealed_by, evidence) in enumerate(rows, start=1):
        filename = url.rsplit("/", 1)[-1]
        print(f"  {idx:2d}. {filename} | repealed_by={repealed_by} | banner={evidence!r}")


def main() -> None:
    env_file = _root / ".env"
    settings = Settings(_env_file=env_file) if env_file.exists() else Settings()
    with psycopg.connect(settings.database_url) as conn:
        with conn.cursor() as cur:
            verify_20_acts(cur)
            verify_10_bangla_acts(cur)
            list_all_23_banners(cur)
            run_10_fts_queries(cur)


if __name__ == "__main__":
    main()
