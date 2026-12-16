"""Statute HTML parser for bdlaws.minlaw.gov.bd (html.parser backend, no lxml)."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime

from bs4 import BeautifulSoup, Tag

_BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

_BANGLA_MONTHS = {
    "জানুয়ারি": 1,
    "জানুয়ারি": 1,
    "ফেব্রুয়ারি": 2,
    "ফেব্রুয়ারি": 2,
    "মার্চ": 3,
    "এপ্রিল": 4,
    "মে": 5,
    "জুন": 6,
    "জুলাই": 7,
    "আগস্ট": 8,
    "সেপ্টেম্বর": 9,
    "অক্টোবর": 10,
    "নভেম্বর": 11,
    "ডিসেম্বর": 12,
}

# Section number at start of txt-details: "151.", "12A.", "[6A.", "১।", "৪."
_SEC_NUM_RE = re.compile(r"^\s*[\[\s]*([0-9]+[A-Za-z]*|[০-৯]+)\s*[.।]")
# Subsection markers inside section body: "(1)", "(a)", "(১)", "(ক)"
_SUBSEC_RE = re.compile(
    r"(?:^|\n|[.।]\s+)(\([0-9a-zA-Z০-৯অ-হ]+\)\s+.*?)(?=(?:\n\s*\([0-9a-zA-Z০-৯অ-হ]+\)\s+)|\Z)",
    re.DOTALL,
)

# Header metadata patterns
_EN_ACT_NO_RE = re.compile(
    r"\(\s*(ACT|ORDINANCE|PRESIDENT['’]S\s+ORDER)\s+NO\.?\s*([IVXLCDM0-9]+)\s+OF\s+(\d{4})\s*\)",
    re.IGNORECASE,
)
_BN_ACT_NO_RE = re.compile(
    r"\(\s*([০-৯0-9]+)\s*সনের\s*([০-৯0-9]+)\s*নং\s*(আইন|অধ্যাদেশ|রাষ্ট্রপতির\s*আদেশ)\s*\)"
)

# Repeal banner year + Act/Ordinance number + kind (D24)
_BN_REPEAL_REF_RE = re.compile(
    r"([০-৯0-9](?:\s*[০-৯0-9]){3})\s*সনের\s*([০-৯0-9]+)\s*নং(?:\s*(আইন|অধ্যাদেশ))?"
)
_EN_REPEAL_REF_RE = re.compile(
    r"(?:(Act|Ordinance)\s+)?No\.?\s*([IVXLCDM0-9]+)\s+of\s+(\d{4})",
    re.IGNORECASE,
)


class ParseError(Exception):
    """Raised when an Act page cannot be parsed reliably."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class ParseReviewItem:
    """Unparseable page routed to the manual review list (never guessed)."""

    source_url: str
    reason: str


@dataclass
class ParsedSection:
    """Single parsed statutory section with subsections and attached footnotes."""

    number: str
    heading: str | None
    body: str
    subsections: list[str]
    amendment_notes: str | None
    position: int


@dataclass
class ParsedAct:
    """Parsed bdlaws Act page ready for DB insertion."""

    source_url: str
    title: str
    act_no: str | None
    year: int | None
    enacted_on: date | None
    kind: str | None
    language: str
    status: str
    status_evidence: str | None
    repealed_by: str | None
    sections: list[ParsedSection]
    footnote_count: int
    repealed_by_kind: str | None = None
    repealing_instrument_identified: bool = True


def normalize_unicode_nfc(text: str) -> str:
    """Normalize text to Unicode NFC (shared across document chunking, queries, and validator)."""
    return unicodedata.normalize("NFC", text)


def bangla_to_arabic_digits(text: str) -> str:
    """Normalize Bangla digits (০-৯) to ASCII digits (0-9)."""
    return text.translate(_BANGLA_DIGITS)


def _clean_ws(text: str) -> str:
    return re.sub(r"[ \t\r\f\v]+", " ", text.replace("\xa0", " ")).strip()


def _clean_multiline(text: str) -> str:
    lines = [_clean_ws(line) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def detect_body_language(text: str) -> str:
    """Detect language from Unicode script ('bn' vs 'en') per D25."""
    bangla = sum(1 for ch in text if "\u0980" <= ch <= "\u09FF")
    latin = sum(1 for ch in text if ("A" <= ch <= "Z") or ("a" <= ch <= "z"))
    return "bn" if bangla > latin else "en"


def _infer_repeal_kind(raw_kind: str | None, banner_text: str) -> str:
    if raw_kind:
        lower = raw_kind.lower()
        if "অধ্যাদেশ" in raw_kind or "ordinance" in lower:
            return "ordinance"
        if "আইন" in raw_kind or "act" in lower:
            return "act"
    if "অধ্যাদেশ" in banner_text or "ordinance" in banner_text.lower():
        return "ordinance"
    if "আইন" in banner_text or re.search(r"\bact\b", banner_text, re.IGNORECASE):
        return "act"
    return "unknown"


def extract_repealed_by_details(banner_text: str) -> tuple[str | None, str | None]:
    """Extract repealing instrument (year/number, kind) from banner text per D24."""
    bn_match = _BN_REPEAL_REF_RE.search(banner_text)
    if bn_match:
        year = bangla_to_arabic_digits(re.sub(r"\s+", "", bn_match.group(1)))
        num = bangla_to_arabic_digits(bn_match.group(2))
        kind = _infer_repeal_kind(bn_match.group(3), banner_text)
        return f"{year}/{num}", kind
    en_match = _EN_REPEAL_REF_RE.search(banner_text)
    if en_match:
        kind = _infer_repeal_kind(en_match.group(1), banner_text)
        return f"{en_match.group(3)}/{en_match.group(2)}", kind
    return None, None


def extract_repealed_by(banner_text: str) -> str | None:
    """Extract repealing Act year & number from banner text per D24."""
    return extract_repealed_by_details(banner_text)[0]


def _parse_header_meta(h4_text: str) -> tuple[str | None, int | None, str | None]:
    norm = _clean_ws(h4_text)
    if not norm:
        return None, None, None
    en_m = _EN_ACT_NO_RE.search(norm)
    if en_m:
        raw_kind = en_m.group(1).upper()
        kind = (
            "ordinance"
            if "ORDINANCE" in raw_kind
            else "presidents_order"
            if "PRESIDENT" in raw_kind
            else "act"
        )
        return en_m.group(2), int(en_m.group(3)), kind
    bn_m = _BN_ACT_NO_RE.search(norm)
    if bn_m:
        year = int(bangla_to_arabic_digits(bn_m.group(1)))
        act_no = bangla_to_arabic_digits(bn_m.group(2))
        raw_kind = bn_m.group(3)
        kind = (
            "ordinance"
            if "অধ্যাদেশ" in raw_kind
            else "presidents_order"
            if "রাষ্ট্রপতি" in raw_kind
            else "act"
        )
        return act_no, year, kind
    return norm, None, None


def _parse_enacted_date(raw_date: str) -> date | None:
    cleaned = _clean_ws(raw_date).strip("[]").strip()
    if not cleaned:
        return None
    # English: "22nd November, 1944"
    en_clean = re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", cleaned, flags=re.IGNORECASE)
    en_clean = re.sub(r"\s*,\s*", ", ", en_clean)
    for fmt in ("%d %B, %Y", "%d %b, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(en_clean, fmt).date()
        except ValueError:
            pass
    # Bangla: "২৪শে ফেব্রুয়ারি , ২০০৯"
    bn_norm = bangla_to_arabic_digits(cleaned)
    bn_norm = re.sub(r"(\d+)(?:শে|ই|ঠা|রা|লা|ম|র্থ|ষ্ঠ|য়)(?=\s|$)", r"\1", bn_norm)
    bn_m = re.search(r"(\d{1,2})\s+([^\s,]+)\s*,?\s*(\d{4})", bn_norm)
    if bn_m:
        day = int(bn_m.group(1))
        month_name = bn_m.group(2)
        year = int(bn_m.group(3))
        month = _BANGLA_MONTHS.get(month_name)
        if month:
            try:
                return date(year, month, day)
            except ValueError:
                return None
    return None


def _extract_footnotes_and_text(node: Tag) -> tuple[str, list[str]]:
    """Extract clean text (preserving <div class='clbr'> linebreaks) and footnote titles."""
    footnotes: list[str] = []
    # Work on a shallow copy by decomposing footnote spans after capturing titles
    for fn in list(node.select("span.footnote")):
        title = _clean_ws(str(fn.get("title") or ""))
        marker = _clean_ws(fn.get_text(" ", strip=True))
        if title:
            footnotes.append(f"[{marker}] {title}" if marker else title)
        fn.decompose()

    for br in node.select("br, div.clbr, div.na"):
        br.replace_with("\n")

    text = _clean_multiline(node.get_text(" ", strip=False))
    return text, footnotes


def decode_bdlaws_bytes(raw: bytes) -> str:
    """Explicitly decode bdlaws UTF-16 bytes; fail loudly on decode error."""
    try:
        text = raw.decode("utf-16")
    except UnicodeDecodeError as exc:
        raise ParseError(f"utf16_decode_failed: {exc}") from exc
    if "\ufffd" in text:
        raise ParseError("utf16_replacement_char_present")
    return text


def parse_bdlaws_html(html: str, *, source_url: str) -> ParsedAct:
    """Parse a bdlaws act-details HTML page into ParsedAct or raise ParseError."""
    soup = BeautifulSoup(html, "html.parser")

    header_sec = soup.select_one("section.bg-act-section")
    if header_sec is None:
        raise ParseError("missing_bg_act_section")

    h3 = header_sec.select_one("h3")
    title = _clean_ws(h3.get_text(" ", strip=True)) if h3 else ""
    if not title:
        raise ParseError("missing_title")

    h4 = header_sec.select_one("h4")
    h4_text = h4.get_text(" ", strip=True) if h4 else ""
    act_no, year, kind = _parse_header_meta(h4_text)

    pub_date_el = soup.select_one("p.publish-date")
    enacted_on = _parse_enacted_date(pub_date_el.get_text(" ", strip=True)) if pub_date_el else None

    banner_el = soup.select_one("section.bt-act-repealed")
    if banner_el is not None:
        banner_text = _clean_ws(banner_el.get_text(" ", strip=True))
        status = "repeal_notice_found"
        status_evidence = banner_text or "bt-act-repealed"
        repealed_by, repealed_by_kind = extract_repealed_by_details(banner_text)
        repealing_instrument_identified = bool(
            repealed_by is not None and repealed_by_kind not in (None, "unknown")
        )
    else:
        status = "no_repeal_notice_found"
        status_evidence = None
        repealed_by = None
        repealed_by_kind = None
        repealing_instrument_identified = True

    row_divs = soup.select("div.row.lineremoves")
    if not row_divs:
        raise ParseError("no_sections_found")

    sections: list[ParsedSection] = []
    total_footnotes = 0
    for pos, row in enumerate(row_divs, start=1):
        head_div = row.select_one("div.txt-head")
        body_div = row.select_one("div.txt-details")
        if body_div is None:
            continue

        head_notes: list[str] = []
        heading: str | None = None
        if head_div is not None:
            head_text, head_notes = _extract_footnotes_and_text(head_div)
            heading = head_text or None

        body_text, body_notes = _extract_footnotes_and_text(body_div)
        if not body_text:
            continue

        all_notes = head_notes + body_notes
        total_footnotes += len(all_notes)
        amendment_notes = "\n".join(all_notes) if all_notes else None

        num_m = _SEC_NUM_RE.match(body_text)
        sec_num = num_m.group(1) if num_m else str(pos)

        subsections = [m.group(1).strip() for m in _SUBSEC_RE.finditer(body_text)]

        sections.append(
            ParsedSection(
                number=sec_num,
                heading=heading,
                body=body_text,
                subsections=subsections,
                amendment_notes=amendment_notes,
                position=pos,
            )
        )

    if not sections:
        raise ParseError("empty_section_bodies")

    combined_body = "\n".join(sec.body for sec in sections)
    language = detect_body_language(combined_body)

    return ParsedAct(
        source_url=source_url,
        title=title,
        act_no=act_no,
        year=year,
        enacted_on=enacted_on,
        kind=kind,
        language=language,
        status=status,
        status_evidence=status_evidence,
        repealed_by=repealed_by,
        repealed_by_kind=repealed_by_kind,
        repealing_instrument_identified=repealing_instrument_identified,
        sections=sections,
        footnote_count=total_footnotes,
    )


def parse_bdlaws_bytes(raw: bytes, *, source_url: str) -> ParsedAct | ParseReviewItem:
    """Decode UTF-16 bytes and parse; route failures to ParseReviewItem."""
    try:
        html = decode_bdlaws_bytes(raw)
        return parse_bdlaws_html(html, source_url=source_url)
    except ParseError as exc:
        return ParseReviewItem(source_url=source_url, reason=exc.reason)
