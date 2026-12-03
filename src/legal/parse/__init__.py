"""bdlaws HTML parser, repeal detector, and review-list routing."""

from legal.parse.bdlaws import (
    ParsedAct,
    ParsedSection,
    ParseError,
    ParseReviewItem,
    bangla_to_arabic_digits,
    decode_bdlaws_bytes,
    detect_body_language,
    extract_repealed_by,
    parse_bdlaws_bytes,
    parse_bdlaws_html,
)

__all__ = [
    "ParseError",
    "ParseReviewItem",
    "ParsedAct",
    "ParsedSection",
    "bangla_to_arabic_digits",
    "decode_bdlaws_bytes",
    "detect_body_language",
    "extract_repealed_by",
    "parse_bdlaws_bytes",
    "parse_bdlaws_html",
]
