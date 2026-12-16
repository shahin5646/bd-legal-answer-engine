"""Fixed texts (English v1) matching docs/architecture.md section 1b."""

from __future__ import annotations

from datetime import date, datetime

from legal.core.boundaries import (
    FIXED_TEXT_ADVICE_REFUSAL,
    FIXED_TEXT_BANGLA_ONLY_EN_V1,
    FIXED_TEXT_NOT_IN_INDEX,
    FIXED_TEXT_REPEAL_TEMPLATE,
    FIXED_TEXT_STALENESS_TEMPLATE,
)

NOT_LEGAL_ADVICE_LINE = "Not legal advice. Check the official source before relying on it."


def format_repeal_text(notice: str) -> str:
    """Format the fixed repeal notice text."""
    cleaned = notice.strip().rstrip(".")
    return FIXED_TEXT_REPEAL_TEMPLATE.format(notice=cleaned)


def format_staleness_text(crawled_at: date | datetime) -> str:
    """Format the fixed staleness warning text."""
    iso_date = crawled_at.date().isoformat() if isinstance(crawled_at, datetime) else crawled_at.isoformat()
    return FIXED_TEXT_STALENESS_TEMPLATE.format(date=iso_date)


__all__ = [
    "FIXED_TEXT_ADVICE_REFUSAL",
    "FIXED_TEXT_BANGLA_ONLY_EN_V1",
    "FIXED_TEXT_NOT_IN_INDEX",
    "FIXED_TEXT_REPEAL_TEMPLATE",
    "FIXED_TEXT_STALENESS_TEMPLATE",
    "NOT_LEGAL_ADVICE_LINE",
    "format_repeal_text",
    "format_staleness_text",
]
