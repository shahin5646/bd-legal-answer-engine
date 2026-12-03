"""Unit tests for SimHash near-duplicate detection and section chunking."""

from __future__ import annotations

import pytest

from legal.index.chunker import DOCUMENT_RECIPE, LONG_SECTION_CHARS, chunk_act_sections
from legal.index.dedup import detect_near_duplicates, hamming_distance, simhash64
from legal.parse.bdlaws import ParsedAct, ParsedSection


def test_simhash_int64_range_and_near_duplicate_canonical_d11() -> None:
    base_text = " ".join(
        [
            "The Contract Act 1872 defines proposal, acceptance, consideration, and",
            "agreements enforceable by law as contracts across Bangladesh.",
            "Every promise and every set of promises, forming the consideration for",
            "each other, is an agreement. An agreement enforceable by law is a contract.",
            "When one person signifies to another his willingness to do or to abstain",
            "from doing anything, with a view to obtaining the assent of that other to",
            "such act or abstinence, he is said to make a proposal.",
            "When the person to whom the proposal is made signifies his assent thereto,",
            "the proposal is said to be accepted. A proposal, when accepted, becomes a",
            "promise. The person making the proposal is called the promisor, and the",
            "person accepting the proposal is called the promisee.",
        ]
    )
    near_text = f"Print View: {base_text}"
    different_text = (
        "সংবিধান ও ফৌজদারি কার্যবিধি অনুযায়ী ম্যাজিস্ট্রেটের ক্ষমতা ও দণ্ডবিধির ধারা ভিন্ন।"
    )

    pages = [
        ("http://bdlaws.minlaw.gov.bd/act-print-9.html", near_text),
        ("http://bdlaws.minlaw.gov.bd/act-details-9.html?lang=bn", base_text),
        ("http://bdlaws.minlaw.gov.bd/act-details-9.html", base_text),
        ("http://bdlaws.minlaw.gov.bd/act-details-367.html", different_text),
    ]

    report = detect_near_duplicates(pages, max_distance=6)
    assert report.duplicate_count == 2

    canon = "http://bdlaws.minlaw.gov.bd/act-details-9.html"
    assert report.entries[canon].canonical_url is None
    assert report.entries["http://bdlaws.minlaw.gov.bd/act-details-9.html?lang=bn"].canonical_url == canon
    assert report.entries["http://bdlaws.minlaw.gov.bd/act-print-9.html"].canonical_url == canon
    assert report.entries["http://bdlaws.minlaw.gov.bd/act-details-367.html"].canonical_url is None

    for entry in report.entries.values():
        assert -(1 << 63) <= entry.simhash < (1 << 63)

    assert hamming_distance(simhash64(base_text), simhash64(different_text)) > 6


def test_chunker_header_and_long_section_split() -> None:
    assert "NFC normalize" in DOCUMENT_RECIPE
    long_sub1 = "(1) " + ("a " * 700)
    long_sub2 = "(2) " + ("b " * 700)
    long_body = f"{long_sub1}\n{long_sub2}"
    assert len(long_body) > LONG_SECTION_CHARS

    act = ParsedAct(
        source_url="http://bdlaws.minlaw.gov.bd/act-details-430.html",
        title="The Example Act",
        act_no="IV",
        year=1999,
        enacted_on=None,
        kind="act",
        language="en",
        status="no_repeal_notice_found",
        status_evidence=None,
        repealed_by=None,
        sections=[
            ParsedSection(
                number="1",
                heading="Short title",
                body="This Act may be called the Example Act.",
                subsections=["This Act may be called the Example Act."],
                amendment_notes=None,
                position=1,
            ),
            ParsedSection(
                number="2",
                heading="Long section",
                body=long_body,
                subsections=[long_sub1, long_sub2],
                amendment_notes=None,
                position=2,
            ),
        ],
        footnote_count=0,
    )

    chunks = chunk_act_sections(act, act_id=10, section_ids=[101, 102])
    assert len(chunks) == 3

    assert chunks[0].id == "act10_sec101_p0"
    assert chunks[0].part_index == 0
    assert chunks[0].text.startswith("The Example Act (1999, Act IV) | Sec 1 | Short title\n")

    assert chunks[1].id == "act10_sec102_p0"
    assert chunks[1].part_index == 0
    assert chunks[2].id == "act10_sec102_p1"
    assert chunks[2].part_index == 1
    assert chunks[2].text.startswith("The Example Act (1999, Act IV) | Sec 2 | Long section\n(2) ")


def test_document_recipe_version_is_defined_and_distinct_for_nfc() -> None:
    from legal.index.chunker import DOCUMENT_RECIPE, DOCUMENT_RECIPE_VERSION

    assert DOCUMENT_RECIPE_VERSION == "doc_recipe_v2_nfc"
    assert "NFC normalize" in DOCUMENT_RECIPE


def test_index_stream_events_calls_stream_dedupe_index_and_skips_duplicate(tmp_path) -> None:
    import hashlib
    from pathlib import Path

    from legal.index.dedup import StreamDedupeIndex, index_stream_events

    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "p0d_act_367_repeals.excerpt.html"
    html = fixture.read_bytes()
    raw_file = Path(tmp_path) / "page.html"
    raw_file.write_bytes(html)
    chash = hashlib.sha256(html).hexdigest()
    event = {
        "url": "http://bdlaws.minlaw.gov.bd/act-details-367.html",
        "raw_path": str(raw_file),
        "content_hash": chash,
    }

    idx = StreamDedupeIndex()
    docs = index_stream_events([event, dict(event)], dedupe_index=idx)
    assert len(docs) == 1
    assert len(docs[0]["chunks"]) >= 1
    assert len(idx.documents) == 1
    assert idx.duplicate_events_skipped == 1


@pytest.mark.integration
def test_index_stream_events_db_on_conflict_and_negative_control(
    tmp_path, isolated_test_db: str
) -> None:
    import hashlib
    from pathlib import Path

    import psycopg

    from legal.index.dedup import StreamDedupeIndex, index_stream_events

    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "p0d_act_367_repeals.excerpt.html"
    html = fixture.read_bytes()
    raw_file = Path(tmp_path) / "page.html"
    raw_file.write_bytes(html)
    chash = hashlib.sha256(html).hexdigest()
    url = "http://bdlaws.minlaw.gov.bd/act-details-367.html"
    event = {
        "url": url,
        "domain": "bdlaws.minlaw.gov.bd",
        "raw_path": str(raw_file),
        "content_hash": chash,
    }

    docs1 = index_stream_events(
        [event, dict(event)], dedupe_index=StreamDedupeIndex(), database_url=isolated_test_db
    )
    assert len(docs1) == 1

    # Fresh StreamDedupeIndex (simulating a separate consumer/restart) still skips via DB ON CONFLICT
    idx2 = StreamDedupeIndex()
    docs2 = index_stream_events([dict(event)], dedupe_index=idx2, database_url=isolated_test_db)
    assert len(docs2) == 0
    assert idx2.duplicate_events_skipped == 1

    with psycopg.connect(isolated_test_db) as conn:
        count = conn.execute("SELECT COUNT(*) FROM crawl_pages WHERE url = %s", (url,)).fetchone()[0]
        assert count == 1

        # Negative control: plain INSERT without ON CONFLICT fails on unique constraint
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute(
                """
                INSERT INTO crawl_pages (url, domain, status_code, content_hash, raw_path)
                VALUES (%s, %s, 200, %s, %s)
                """,
                (url, "bdlaws.minlaw.gov.bd", chash, str(raw_file)),
            )
