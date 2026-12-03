"""SimHash near-duplicate detection and D11 canonical URL selection."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urlparse

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_MASK64 = (1 << 64) - 1
_SIGN_BIT = 1 << 63


def _to_signed_int64(val: int) -> int:
    val &= _MASK64
    return val - (1 << 64) if val >= _SIGN_BIT else val


def _hash_token64(token: str) -> int:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big")


def simhash64(text: str) -> int:
    """Compute a 64-bit SimHash over unique 3-word shingles as signed int64."""
    normalized = unicodedata.normalize("NFC", text).lower()
    tokens = _TOKEN_RE.findall(normalized)
    if not tokens:
        return 0

    if len(tokens) >= 3:
        features = {" ".join(tokens[i : i + 3]) for i in range(len(tokens) - 2)}
    else:
        features = set(tokens)

    weights = [0] * 64
    for feat in features:
        h = _hash_token64(feat)
        for bit in range(64):
            if (h >> bit) & 1:
                weights[bit] += 1
            else:
                weights[bit] -= 1

    fingerprint = 0
    for bit, weight in enumerate(weights):
        if weight > 0:
            fingerprint |= 1 << bit
    return _to_signed_int64(fingerprint)


def hamming_distance(a: int, b: int) -> int:
    """Bitwise Hamming distance between two 64-bit SimHash values."""
    return ((a ^ b) & _MASK64).bit_count()


def canonical_rank(url: str) -> tuple[int, int, str]:
    """Rank URLs per D11: act-details-<n>.html without query params is canonical."""
    parsed = urlparse(url)
    path = parsed.path.lower()
    has_query = 1 if parsed.query else 0
    is_print = "print" in path or "print" in parsed.query.lower()

    if "/act-details-" in path and not is_print:
        tier = 0 if not has_query else 1
    elif is_print:
        tier = 2
    else:
        tier = 3
    return (tier, len(url), url)


@dataclass(frozen=True)
class DedupEntry:
    """Result for a single crawled page."""

    url: str
    simhash: int
    canonical_url: str | None


@dataclass(frozen=True)
class DedupReport:
    """Batch near-duplicate detection summary."""

    entries: dict[str, DedupEntry]
    duplicate_count: int
    clusters: list[tuple[str, list[str]]]


def detect_near_duplicates(
    pages: Sequence[tuple[str, str]],
    max_distance: int = 3,
) -> DedupReport:
    """Compute SimHash for each (url, text) and group near-duplicates by D11 rank."""
    hashed: list[tuple[str, int]] = [(url, simhash64(text)) for url, text in pages]
    if not hashed:
        return DedupReport(entries={}, duplicate_count=0, clusters=[])

    # Sort best-canonical-first so the canonical URL is always the cluster representative.
    ordered = sorted(hashed, key=lambda item: canonical_rank(item[0]))
    representatives: list[tuple[str, int]] = []
    cluster_members: dict[str, list[str]] = {}
    entries: dict[str, DedupEntry] = {}
    duplicate_count = 0

    for url, fp in ordered:
        matched_canon: str | None = None
        for rep_url, rep_fp in representatives:
            if hamming_distance(fp, rep_fp) <= max_distance:
                matched_canon = rep_url
                break

        if matched_canon is None:
            representatives.append((url, fp))
            cluster_members[url] = []
            entries[url] = DedupEntry(url=url, simhash=fp, canonical_url=None)
        else:
            duplicate_count += 1
            cluster_members[matched_canon].append(url)
            entries[url] = DedupEntry(url=url, simhash=fp, canonical_url=matched_canon)

    clusters = [(canon, dups) for canon, dups in cluster_members.items() if dups]
    return DedupReport(entries=entries, duplicate_count=duplicate_count, clusters=clusters)


class StreamDedupeIndex:
    """Idempotent index-side consumer deduping at-least-once stream events on (url, content_hash)."""

    def __init__(self) -> None:
        self.documents: dict[str, str] = {}
        self.duplicate_events_skipped: int = 0

    def ingest_event(self, payload: dict[str, str]) -> bool:
        """Record document by ``url`` and ``content_hash``; return False for duplicate events."""
        url = payload["url"]
        content_hash = payload["content_hash"]
        if self.documents.get(url) == content_hash:
            self.duplicate_events_skipped += 1
            return False
        self.documents[url] = content_hash
        return True


def index_stream_events(
    events: Sequence[dict[str, str]],
    *,
    dedupe_index: StreamDedupeIndex,
    database_url: str | None = None,
) -> list[dict[str, object]]:
    """Production stream indexer: dedupe via StreamDedupeIndex and DB ON CONFLICT, then parse/chunk."""
    from pathlib import Path

    from legal.core.urls import extract_domain
    from legal.index.chunker import chunk_act_sections
    from legal.parse.bdlaws import ParsedAct, ParseError, parse_bdlaws_bytes, parse_bdlaws_html

    indexed: list[dict[str, object]] = []
    conn = None
    if database_url is not None:
        import psycopg

        conn = psycopg.connect(database_url)
    try:
        for event in events:
            if not dedupe_index.ingest_event(event):
                continue
            if conn is not None:
                domain = event.get("domain") or extract_domain(event["url"])
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO crawl_pages (url, domain, status_code, content_hash, raw_path)
                        VALUES (%s, %s, 200, %s, %s)
                        ON CONFLICT (url, content_hash) DO NOTHING
                        RETURNING url
                        """,
                        (event["url"], domain, event["content_hash"], event.get("raw_path")),
                    )
                    inserted = cur.fetchone()
                conn.commit()
                if inserted is None:
                    dedupe_index.duplicate_events_skipped += 1
                    continue
            raw_bytes = Path(event["raw_path"]).read_bytes()
            if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
                res = parse_bdlaws_bytes(raw_bytes, source_url=event["url"])
                if not isinstance(res, ParsedAct):
                    continue
                parsed = res
            else:
                try:
                    parsed = parse_bdlaws_html(raw_bytes.decode("utf-8"), source_url=event["url"])
                except (UnicodeDecodeError, ParseError):
                    continue
            section_ids = list(range(1, len(parsed.sections) + 1))
            chunks = chunk_act_sections(parsed, act_id=len(indexed) + 1, section_ids=section_ids)
            indexed.append({"url": event["url"], "act_title": parsed.title, "chunks": chunks})
    finally:
        if conn is not None:
            conn.close()
    return indexed
