"""Parser tests on Phase 0d UTF-8 fixtures and error/review-list handling."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from legal.parse.bdlaws import (
    ParseReviewItem,
    extract_repealed_by,
    parse_bdlaws_bytes,
    parse_bdlaws_html,
)

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"


def test_parse_fixture_367_constitution_repeals_nullable_header() -> None:
    html = (FIXTURES_DIR / "p0d_act_367_repeals.excerpt.html").read_text(encoding="utf-8")
    act = parse_bdlaws_html(html, source_url="http://bdlaws.minlaw.gov.bd/act-details-367.html")

    assert "Constitution" in act.title
    assert act.act_no is None
    assert act.year is None
    assert act.enacted_on is None
    assert act.language == "en"
    assert act.status == "no_repeal_notice_found"
    assert act.repealed_by is None
    assert len(act.sections) == 1
    sec = act.sections[0]
    assert sec.number == "151"
    assert sec.heading == "Repeals"
    assert len(sec.subsections) == 8


def test_parse_fixture_1001_bangla_with_repeal_clause() -> None:
    html = (FIXTURES_DIR / "p0d_act_1001_bn_repeal.excerpt.html").read_text(encoding="utf-8")
    act = parse_bdlaws_html(html, source_url="http://bdlaws.minlaw.gov.bd/act-details-1001.html")

    assert act.language == "bn"
    assert act.act_no == "2"
    assert act.year == 2009
    assert act.kind == "act"
    assert act.enacted_on == date(2009, 2, 24)
    assert act.status == "no_repeal_notice_found"
    assert len(act.sections) == 4
    assert act.sections[0].number == "১"
    assert len(act.sections[0].subsections) >= 2
    assert act.sections[3].number == "৪"
    assert "রহিতকরণ" in (act.sections[3].heading or "")


def test_parse_fixture_209_repeal_banner_and_footnotes() -> None:
    html = (FIXTURES_DIR / "p0d_act_209_repealed_sections.excerpt.html").read_text(encoding="utf-8")
    act = parse_bdlaws_html(html, source_url="http://bdlaws.minlaw.gov.bd/act-details-209.html")

    assert act.title == "The Public Debt Act, 1944"
    assert act.act_no == "XVIII"
    assert act.year == 1944
    assert act.kind == "act"
    assert act.enacted_on == date(1944, 11, 22)
    assert act.language == "en"
    assert act.status == "repeal_notice_found"
    assert act.status_evidence is not None
    assert "রহিত করা হইয়াছে" in act.status_evidence
    assert act.repealed_by == "2022/17"
    assert len(act.sections) == 3
    assert act.footnote_count >= 1
    assert any(sec.amendment_notes for sec in act.sections)


def test_parse_fixture_430_empty_heading_and_footnotes() -> None:
    html = (FIXTURES_DIR / "p0d_act_430_footnotes.excerpt.html").read_text(encoding="utf-8")
    act = parse_bdlaws_html(html, source_url="http://bdlaws.minlaw.gov.bd/act-details-430.html")

    assert act.act_no == "VIII"
    assert act.year == 1973
    assert act.language == "en"
    assert len(act.sections) == 4
    assert act.sections[0].heading is None
    assert act.sections[1].number == "2"
    assert act.sections[1].amendment_notes is not None
    assert "substituted" in act.sections[1].amendment_notes


def test_unparseable_and_bad_bytes_go_to_review_list() -> None:
    nav_only = (FIXTURES_DIR / "act_1_old.excerpt.html").read_text(encoding="utf-8")
    item1 = parse_bdlaws_bytes(nav_only.encode("utf-16"), source_url="http://example.test/act-1.html")
    assert isinstance(item1, ParseReviewItem)
    assert item1.reason in {"missing_bg_act_section", "missing_title", "no_sections_found"}

    bad_bytes = parse_bdlaws_bytes(b"\xff", source_url="http://example.test/bad.html")
    assert isinstance(bad_bytes, ParseReviewItem)
    assert bad_bytes.reason.startswith("utf16_decode_failed")


def test_extract_repealed_by_whitespace_tolerant_year() -> None:
    banner_314 = (
        "এই অধ্যাদেশ বাংলাদেশ সড়ক পরিবহণ কর্পোরেশন আইন, ২০২০ "
        "( ২০ ২০ সনের ৫ নং আইন ) দ্বারা রহিত করা হইয়াছে ।"
    )
    assert extract_repealed_by(banner_314) == "2020/5"


def test_extract_repealed_by_kind_act_and_ordinance() -> None:
    from legal.parse.bdlaws import extract_repealed_by_details

    banner_840 = (
        "এই আইন আমানত সুরক্ষা অধ্যাদেশ , ২০২৫ "
        "( ২০২৫ সনের ৬৪ নং অধ্যাদেশ ) দ্বারা রহিত করা হইয়াছে।"
    )
    assert extract_repealed_by_details(banner_840) == ("2025/64", "ordinance")

    banner_314 = (
        "এই অধ্যাদেশ বাংলাদেশ সড়ক পরিবহণ কর্পোরেশন আইন, ২০২০ "
        "( ২০ ২০ সনের ৫ নং আইন ) দ্বারা রহিত করা হইয়াছে ।"
    )
    assert extract_repealed_by_details(banner_314) == ("2020/5", "act")


def test_extract_repealed_by_unknown_kind_and_unidentified_flag() -> None:
    from legal.parse.bdlaws import extract_repealed_by_details

    banner_unknown = "এই বিধান ২০২২ সনের ১৭ নং দ্বারা রহিত করা হইয়াছে।"
    assert extract_repealed_by_details(banner_unknown) == ("2022/17", "unknown")

    html = f"""
    <html><body>
      <section class="bg-act-section">
        <h3>Test Repealed</h3>
        <h4>(2020 সনের ৫ নং)</h4>
      </section>
      <section class="bt-act-repealed">{banner_unknown}</section>
      <div class="row lineremoves">
        <div class="txt-details">১। সংক্ষিপ্ত শিরোনাম।</div>
      </div>
    </body></html>
    """
    act = parse_bdlaws_html(html, source_url="http://bdlaws.minlaw.gov.bd/act-details-9999.html")
    assert act.status == "repeal_notice_found"
    assert act.repealed_by == "2022/17"
    assert act.repealed_by_kind == "unknown"
    assert act.repealing_instrument_identified is False


def test_parse_bracketed_inserted_section_number() -> None:
    html = """
    <html><body>
      <section class="bg-act-section">
        <h3>The Explosive Substances Act, 1908</h3>
        <h4>(ACT NO. VI OF 1908)</h4>
      </section>
      <div class="row lineremoves">
        <div class="txt-head">Short title</div>
        <div class="txt-details">1. This Act may be called the Explosive Substances Act, 1908.</div>
      </div>
      <div class="row lineremoves">
        <div class="txt-head">Time limit for completion of investigation</div>
        <div class="txt-details">[<span class="footnote" title="Section 6A was inserted">9</span>[6A. (1) Notwithstanding anything contained...]]</div>
      </div>
    </body></html>
    """
    act = parse_bdlaws_html(html, source_url="http://bdlaws.minlaw.gov.bd/act-details-87.html")
    assert len(act.sections) == 2
    assert act.sections[1].number == "6A"
    assert act.sections[1].position == 2
