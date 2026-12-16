"""Deterministic Act catalog and query-to-Act resolver."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import psycopg

from legal.answer.normalizer import normalize_query

logger = logging.getLogger(__name__)

_PUNCT_RE = re.compile(r"[^\w\s]+")
_WS_RE = re.compile(r"\s+")
_YEAR_RE = re.compile(r"\b(1[89]\d{2}|20\d{2})\b")
_TRAILING_YEAR_RE = re.compile(r",?\s*\b(1[89]\d{2}|20\d{2})\b$")

REPEAL_INTENT_KEYWORDS: tuple[str, ...] = (
    "repealed",
    "repeal",
    "old law",
    "replaced",
    "no longer in force",
    "formerly",
    "superseded",
    "abolished",
    "rescinded",
    "revoked",
    "রহিত",
    "বিলুপ্ত",
    "বাতিল",
    "পূর্বের আইন",
    "পুরনো আইন",
    "পুরাতন আইন",
)
_BANGLA_CHAR_RE = re.compile(r"[\u0980-\u09FF]")


@dataclass(frozen=True)
class CatalogAct:
    """Known statute entry (indexed, repealed, or not_indexed)."""

    title: str
    year: int | None = None
    aliases: tuple[str, ...] = ()
    status: Literal["indexed", "repealed", "not_indexed"] = "not_indexed"
    repeal_notice: str | None = None
    successor_law: str | None = None
    act_id: int | None = None


@dataclass(frozen=True)
class ActResolution:
    """Result of deterministic Act matching."""

    act: CatalogAct
    matched_term: str
    score: tuple[int, int, int]


# Known non-indexed and repealed Acts not yet in the indexed sample.
DEFAULT_ACT_CATALOG: tuple[CatalogAct, ...] = (
    CatalogAct(
        title="Cyber Security Act, 2023",
        year=2023,
        aliases=("cyber security act", "csa 2023", "cyber law", "cyber security act 2023"),
        status="not_indexed",
    ),
    CatalogAct(
        title="Digital Security Act, 2018",
        year=2018,
        aliases=("digital security act", "dsa 2018", "digital security act 2018"),
        status="repealed",
        repeal_notice="Repealed by the Cyber Security Act, 2023 (Act No. 39 of 2023).",
        successor_law="Cyber Security Act, 2023",
    ),
    CatalogAct(
        title="Money Laundering Prevention Act, 2012",
        year=2012,
        aliases=("money laundering prevention act", "mlpa 2012", "money laundering act"),
        status="not_indexed",
    ),
    CatalogAct(
        title="Information and Communication Technology Act, 2006",
        year=2006,
        aliases=("ict act 2006", "information and communication technology act"),
        status="not_indexed",
    ),
)

# Extra aliases attached when matching DB-indexed Acts by normalized base title.
STATIC_ACT_ALIASES: dict[str, tuple[str, ...]] = {
    "explosive substances act": ("explosive substances act", "explosive substances act 1908"),
    "penal code": ("penal code", "bangladesh penal code", "bpc"),
    "code of criminal procedure": ("code of criminal procedure", "crpc"),
    "code of civil procedure": ("code of civil procedure", "cpc"),
    "evidence act": ("evidence act",),
    "contract act": ("contract act",),
}


def _norm_phrase(text: str) -> str:
    cleaned = _PUNCT_RE.sub(" ", normalize_query(text).lower())
    cleaned = _WS_RE.sub(" ", cleaned).strip()
    if cleaned.startswith("the "):
        cleaned = cleaned[4:]
    return cleaned


def _base_title(title: str) -> str:
    return _TRAILING_YEAR_RE.sub("", _norm_phrase(title)).strip()


def merge_catalog(
    static_entries: Sequence[CatalogAct],
    db_entries: Sequence[CatalogAct],
) -> list[CatalogAct]:
    """Merge DB-indexed Acts over static defaults, preserving aliases."""
    static_by_base: dict[str, CatalogAct] = {_base_title(a.title): a for a in static_entries}
    merged: list[CatalogAct] = []
    seen_bases: set[str] = set()

    for db_act in db_entries:
        base = _base_title(db_act.title)
        seen_bases.add(base)
        extra_aliases: list[str] = list(db_act.aliases)
        if base in static_by_base:
            extra_aliases.extend(static_by_base[base].aliases)
        if base in STATIC_ACT_ALIASES:
            extra_aliases.extend(STATIC_ACT_ALIASES[base])
        deduped = tuple(dict.fromkeys(extra_aliases))
        merged.append(
            CatalogAct(
                title=db_act.title,
                year=db_act.year,
                aliases=deduped,
                status=db_act.status,
                repeal_notice=db_act.repeal_notice,
                successor_law=db_act.successor_law,
                act_id=db_act.act_id,
            )
        )

    for st in static_entries:
        base = _base_title(st.title)
        if base not in seen_bases:
            merged.append(st)
    return merged


def load_catalog_from_db(
    database_url: str,
    languages: Sequence[str] = ("en",),
) -> list[CatalogAct]:
    """Load Acts from Postgres `acts` and merge with `DEFAULT_ACT_CATALOG`."""
    langs = list(languages) or ["en"]
    db_entries: list[CatalogAct] = []
    try:
        with psycopg.connect(database_url, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, title, year, status, status_evidence, repealed_by
                    FROM acts
                    WHERE language = ANY(%s)
                    ORDER BY id
                    """,
                    (langs,),
                )
                for act_id, title, year, status, status_evidence, repealed_by in cur.fetchall():
                    act_status: Literal["indexed", "repealed", "not_indexed"] = (
                        "repealed" if status == "repeal_notice_found" else "indexed"
                    )
                    db_entries.append(
                        CatalogAct(
                            title=title,
                            year=year,
                            status=act_status,
                            repeal_notice=status_evidence,
                            successor_law=repealed_by,
                            act_id=act_id,
                        )
                    )
    except Exception:
        logger.warning("Failed to load Act catalog from DB; using static catalog", exc_info=True)
        return list(DEFAULT_ACT_CATALOG)
    return merge_catalog(DEFAULT_ACT_CATALOG, db_entries)


def resolve_act(query: str, catalog: Sequence[CatalogAct]) -> ActResolution | None:
    """Deterministically match a query against catalog titles, years, and aliases."""
    norm_q = _norm_phrase(query)
    if not norm_q:
        return None
    query_years = {int(y) for y in _YEAR_RE.findall(norm_q)}

    best: ActResolution | None = None
    for act in catalog:
        if query_years and act.year is not None and act.year not in query_years:
            continue

        candidates = [_norm_phrase(act.title), _base_title(act.title)]
        candidates.extend(_norm_phrase(a) for a in act.aliases)

        for phrase in dict.fromkeys(p for p in candidates if p):
            if re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", norm_q):
                year_bonus = 1 if (act.year is not None and act.year in query_years) else 0
                score = (year_bonus, len(phrase.split()), len(phrase))
                if best is None or score > best.score:
                    best = ActResolution(act=act, matched_term=phrase, score=score)
    return best


def detect_repeal_intent(
    query: str,
    catalog: Sequence[CatalogAct] = DEFAULT_ACT_CATALOG,
) -> tuple[bool, str | None]:
    """Detect repeal intent via English/Bangla keywords or resolved repealed catalog Act."""
    norm_q = normalize_query(query)
    if not norm_q:
        return False, None
    lower_q = norm_q.lower()

    for kw in REPEAL_INTENT_KEYWORDS:
        if _BANGLA_CHAR_RE.search(kw):
            if kw in norm_q:
                return True, f"keyword:{kw}"
        elif re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", lower_q):
            return True, f"keyword:{kw}"

    res = resolve_act(norm_q, catalog)
    if res is not None and res.act.status == "repealed":
        return True, f"repealed_act:{res.act.title}"

    return False, None
