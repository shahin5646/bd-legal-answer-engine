"""Parse the 100 smoke-crawled raw Acts, load into local Postgres, and test 'simple' FTS.

Reads URLs from logs/smoke_crawl.log (the 100 act-details-<n>.html pages) and
raw UTF-16 bytes from data/raw/. Never makes network requests. Never prints page bodies.

Usage:
    uv run python scripts/parse_smoke_100.py
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import psycopg

_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root / "src"))

from legal.core.config import Settings  # noqa: E402
from legal.index.chunker import LONG_SECTION_CHARS, chunk_act_sections  # noqa: E402
from legal.index.dedup import detect_near_duplicates  # noqa: E402
from legal.parse.bdlaws import ParsedAct, ParseReviewItem, parse_bdlaws_bytes  # noqa: E402

LOG_FILE = _root / "logs" / "smoke_crawl.log"
RAW_DIR = _root / "data" / "raw"
TOTAL_LISTED_ACTS = 1688


def load_smoke_urls() -> list[str]:
    urls: list[str] = []
    for line in LOG_FILE.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        url = rec["url"]
        if "/act-details-" in url and url not in urls:
            urls.append(url)
    return urls


def estimate_chunks_for_act(act: ParsedAct) -> int:
    count = 0
    for sec in act.sections:
        if len(sec.body) > LONG_SECTION_CHARS and len(sec.subsections) > 1:
            count += len(sec.subsections)
        else:
            count += 1
    return count


def main() -> None:
    urls = load_smoke_urls()
    assert len(urls) == 100, f"Expected 100 Act URLs in {LOG_FILE}, got {len(urls)}"

    parsed_acts: list[tuple[str, Path, bytes, ParsedAct]] = []
    review_list: list[ParseReviewItem] = []

    for url in urls:
        filename = url.rsplit("/", 1)[-1]
        raw_path = RAW_DIR / filename
        if not raw_path.exists():
            review_list.append(ParseReviewItem(source_url=url, reason="raw_file_missing"))
            continue
        raw_bytes = raw_path.read_bytes()
        result = parse_bdlaws_bytes(raw_bytes, source_url=url)
        if isinstance(result, ParseReviewItem):
            review_list.append(result)
        else:
            parsed_acts.append((url, raw_path, raw_bytes, result))

    total_sections = sum(len(a.sections) for _, _, _, a in parsed_acts)
    total_footnotes = sum(a.footnote_count for _, _, _, a in parsed_acts)
    en_count = sum(1 for _, _, _, a in parsed_acts if a.language == "en")
    bn_count = sum(1 for _, _, _, a in parsed_acts if a.language == "bn")
    banner_count = sum(1 for _, _, _, a in parsed_acts if a.status == "repeal_notice_found")
    repealed_by_matched = sum(1 for _, _, _, a in parsed_acts if a.repealed_by is not None)
    repealed_by_acts = sum(1 for _, _, _, a in parsed_acts if a.repealed_by_kind == "act")
    repealed_by_ords = sum(1 for _, _, _, a in parsed_acts if a.repealed_by_kind == "ordinance")
    sample_chunks = sum(estimate_chunks_for_act(a) for _, _, _, a in parsed_acts)

    dedup_inputs = [
        (url, f"{act.title}\n" + "\n".join(sec.body for sec in act.sections))
        for url, _, _, act in parsed_acts
    ]
    dedup_report = detect_near_duplicates(dedup_inputs, max_distance=3)

    print("=== PARSE REPORT (100 SMOKE ACTS) ===")
    print(f"Pages parsed:        {len(parsed_acts)} of {len(urls)}")
    print(f"Review list:         {len(review_list)} of {len(urls)}")
    for item in review_list:
        print(f"  - {item.source_url}: {item.reason}")
    print(f"Total sections:      {total_sections}")
    print(f"Total footnotes:     {total_footnotes}")
    print(f"Language split:      en={en_count} of {len(parsed_acts)}, bn={bn_count} of {len(parsed_acts)}")
    print(
        f"Repeal banners:      {banner_count} of {len(parsed_acts)} "
        f"(repealed_by matched: {repealed_by_matched} of {banner_count}; "
        f"act={repealed_by_acts}, ordinance={repealed_by_ords})"
    )
    print(f"Near-duplicates:     {dedup_report.duplicate_count} of {len(parsed_acts)} (Hamming <= 3)")
    if dedup_report.clusters:
        title_by_url = {u: a.title for u, _, _, a in parsed_acts}
        sec_by_url = {u: len(a.sections) for u, _, _, a in parsed_acts}
        for canon_url, dup_urls in dedup_report.clusters:
            print(f"  cluster canon: {canon_url} ({title_by_url[canon_url]}, {sec_by_url[canon_url]} secs)")
            for d_url in dup_urls:
                print(f"    dup: {d_url} ({title_by_url[d_url]}, {sec_by_url[d_url]} secs)")

    if parsed_acts:
        avg_sec = total_sections / len(parsed_acts)
        avg_chk = sample_chunks / len(parsed_acts)
        est_sec = round(avg_sec * TOTAL_LISTED_ACTS)
        est_chk = round(avg_chk * TOTAL_LISTED_ACTS)
        print(
            f"1,688-Act estimate:  ~{est_sec:,} sections / ~{est_chk:,} chunks "
            f"(assumptions: mean {avg_sec:.2f} sections/Act and {avg_chk:.2f} chunks/Act "
            f"from {len(parsed_acts)} stratified Acts; sections > {LONG_SECTION_CHARS} chars "
            f"split by subsection; does not account for unparsed pages)"
        )

    # Load into local Postgres & test 'simple' FTS
    env_file = _root / ".env"
    settings = Settings(_env_file=env_file) if env_file.exists() else Settings()
    now = datetime.now(UTC)

    with psycopg.connect(settings.database_url) as conn:
        with conn.cursor() as cur:
            # Reset tables idempotently for this W2 smoke load
            cur.execute("TRUNCATE feedback, answers, chunks, sections, acts, crawl_pages RESTART IDENTITY CASCADE")

            for url, raw_path, raw_bytes, act in parsed_acts:
                content_hash = hashlib.sha256(raw_bytes).hexdigest()
                dedup_entry = dedup_report.entries[url]
                cur.execute(
                    """
                    INSERT INTO crawl_pages (
                        url, domain, status_code, content_hash, simhash,
                        canonical_url, fetched_at, raw_path
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        url,
                        "bdlaws.minlaw.gov.bd",
                        200,
                        content_hash,
                        dedup_entry.simhash,
                        dedup_entry.canonical_url,
                        now,
                        str(raw_path.relative_to(_root)),
                    ),
                )
                cur.execute(
                    """
                    INSERT INTO acts (
                        source_url, title, act_no, year, enacted_on, kind,
                        language, status, status_evidence, repealed_by, repealed_by_kind, crawled_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        url,
                        act.title,
                        act.act_no,
                        act.year,
                        act.enacted_on,
                        act.kind,
                        act.language,
                        act.status,
                        act.status_evidence,
                        act.repealed_by,
                        act.repealed_by_kind,
                        now,
                    ),
                )
                act_id = cur.fetchone()[0]

                section_ids: list[int] = []
                for sec in act.sections:
                    cur.execute(
                        """
                        INSERT INTO sections (act_id, number, heading, body, amendment_notes, position)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        RETURNING id
                        """,
                        (act_id, sec.number, sec.heading, sec.body, sec.amendment_notes, sec.position),
                    )
                    section_ids.append(cur.fetchone()[0])

                for chunk in chunk_act_sections(act, act_id=act_id, section_ids=section_ids):
                    cur.execute(
                        """
                        INSERT INTO chunks (id, section_id, act_id, part_index, text, index_version)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (chunk.id, chunk.section_id, chunk.act_id, chunk.part_index, chunk.text, "w2_fts_smoke"),
                    )

            conn.commit()

            # Test Postgres 'simple' FTS config on English and Bangla queries
            print("\n=== POSTGRES 'simple' FTS TEST ===")
            for query in ("repeal", "court", "penalty", "আদালত", "রহিত"):
                cur.execute(
                    """
                    SELECT count(*),
                           min(a.title || ' [Sec ' || s.number || ']')
                    FROM chunks c
                    JOIN sections s ON s.id = c.section_id
                    JOIN acts a ON a.id = c.act_id
                    WHERE c.fts @@ plainto_tsquery('simple', %s)
                    """,
                    (query,),
                )
                hit_count, sample_title = cur.fetchone()
                print(f"  query={query!r}: {hit_count} chunk hits (sample: {sample_title})")


if __name__ == "__main__":
    main()
