"""FTS retrieval, RRF fusion, status filter, and D6 logged rerank fallback."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence

import psycopg

from legal.answer.interfaces import EmbedderProtocol
from legal.answer.normalizer import extract_query_targets, normalize_query
from legal.answer.schemas import CitationMetadata, QueryPlan, RetrievedChunk

logger = logging.getLogger(__name__)

# Standard English stopword list for FTS OR-query construction.
# Bangla stopword decision: no Bangla stopword list is invented here (D19/D20 require
# owner/Bangla-reader sign-off); Bangla tokens pass through intact after NFC normalization.
_EN_STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "about", "an", "and", "are", "as", "at", "be", "been", "being", "by",
        "can", "could", "did", "do", "does", "for", "from", "had", "has", "have",
        "how", "in", "into", "is", "it", "its", "many", "may", "might", "must",
        "no", "not", "of", "on", "or", "said", "say", "says", "shall", "should",
        "state", "states", "that", "the", "these", "this", "those", "to", "under",
        "was", "were", "what", "when", "where", "which", "who", "whom", "whose",
        "why", "will", "with", "would",
    }
)
# Keep Unicode combining marks attached to their base letters so Bangla words stay intact.
_TOKEN_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)


def build_fts_or_tsquery(query_text: str) -> str:
    """Build a Postgres ``to_tsquery('simple', ...)`` OR expression without English stopwords."""
    norm_q = normalize_query(query_text)
    raw_tokens = _TOKEN_RE.findall(norm_q.lower())
    if not raw_tokens:
        return ""
    filtered = [t for t in raw_tokens if t not in _EN_STOPWORDS]
    tokens = filtered or raw_tokens
    seen: set[str] = set()
    unique: list[str] = []
    for tok in tokens:
        if tok not in seen:
            seen.add(tok)
            unique.append(tok)
    return " | ".join(unique)


def get_active_index_versions(database_url: str) -> list[str]:
    """Return only active, populated index_versions; ignore experimental/unpopulated rows."""
    with psycopg.connect(database_url, connect_timeout=2) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT version
                FROM index_versions
                WHERE status = 'active' AND is_populated = TRUE
                ORDER BY created_at DESC, version
                """
            )
            return [row[0] for row in cur.fetchall()]


def reciprocal_rank_fusion(
    ranked_lists: Sequence[Sequence[RetrievedChunk]],
    *,
    k: int = 60,
) -> list[RetrievedChunk]:
    """Fuse multiple ranked chunk lists using Reciprocal Rank Fusion (RRF)."""
    scores: dict[str, float] = {}
    best_chunk: dict[str, RetrievedChunk] = {}
    best_dense: dict[str, float] = {}
    best_fts: dict[str, float] = {}

    for lst in ranked_lists:
        for rank, chunk in enumerate(lst, start=1):
            scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0.0) + 1.0 / (k + rank)
            if chunk.chunk_id not in best_chunk:
                best_chunk[chunk.chunk_id] = chunk
            if chunk.dense_score is not None:
                prev = best_dense.get(chunk.chunk_id)
                best_dense[chunk.chunk_id] = (
                    chunk.dense_score if prev is None else max(prev, chunk.dense_score)
                )
            if chunk.fts_score is not None:
                prev_f = best_fts.get(chunk.chunk_id)
                best_fts[chunk.chunk_id] = (
                    chunk.fts_score if prev_f is None else max(prev_f, chunk.fts_score)
                )

    ordered_ids = sorted(scores.keys(), key=lambda cid: (-scores[cid], cid))
    return [
        best_chunk[cid].model_copy(
            update={
                "score": scores[cid],
                "dense_score": best_dense.get(cid, best_chunk[cid].dense_score),
                "fts_score": best_fts.get(cid, best_chunk[cid].fts_score),
            }
        )
        for cid in ordered_ids
    ]


def rerank_with_fallback(
    chunks: list[RetrievedChunk],
    reranker: Callable[[list[RetrievedChunk]], list[RetrievedChunk]] | None = None,
) -> tuple[list[RetrievedChunk], bool]:
    """Apply optional reranker; per D6, default to RRF order and log fallback."""
    if reranker is None:
        logger.info("D6 reranker disabled (RRF-only mode); using RRF order.")
        return chunks, True
    try:
        return reranker(chunks), False
    except Exception as exc:
        logger.warning("Reranker failed (%s); falling back to RRF order.", exc)
        return chunks, True


def apply_status_filter(
    chunks: Sequence[RetrievedChunk],
    *,
    allow_repealed: bool = False,
) -> tuple[list[RetrievedChunk], list[RetrievedChunk]]:
    """Separate current/unknown-status chunks from repealed chunks unless allow_repealed=True."""
    if allow_repealed:
        return list(chunks), []

    kept: list[RetrievedChunk] = []
    dropped: list[RetrievedChunk] = []
    for chunk in chunks:
        if chunk.metadata.status == "repeal_notice_found":
            dropped.append(chunk)
        else:
            kept.append(chunk)
    return kept, dropped


_VALID_MODES = frozenset({"fts", "dense", "rrf"})
_ACTIVE_EMBEDDING_COLUMN = "embedding_openai_3_large"


def _halfvec_literal(vec: Sequence[float]) -> str:
    return "[" + ",".join(f"{float(x):.6f}" for x in vec) + "]"


class PostgresFTSRetriever:
    """Postgres FTS + dense pgvector retriever with RRF fusion (P-E3)."""

    def __init__(
        self,
        database_url: str,
        *,
        languages: Sequence[str] = ("en",),
        retrieval_mode: str = "fts",
        embedder: EmbedderProtocol | None = None,
    ) -> None:
        mode = retrieval_mode.strip().lower()
        if mode not in _VALID_MODES:
            raise ValueError(f"Unsupported retrieval_mode={retrieval_mode!r}; expected one of {sorted(_VALID_MODES)}")
        self._database_url = database_url
        self._languages = list(languages) or ["en"]
        self._retrieval_mode = mode
        self._embedder = embedder

    def _query_fts(
        self,
        cur: psycopg.Cursor,
        query_text: str,
        *,
        act_name: str | None = None,
        section_number: str | None = None,
        limit: int = 10,
    ) -> list[RetrievedChunk]:
        tsq = build_fts_or_tsquery(query_text)
        if not tsq:
            return []
        where_clauses = ["c.fts @@ to_tsquery('simple', %s)", "a.language = ANY(%s)"]
        params: list[object] = [tsq, tsq, self._languages]

        if act_name:
            where_clauses.append("a.title ILIKE %s")
            params.append(f"%{act_name.strip()}%")
        if section_number:
            where_clauses.append("s.number = %s")
            params.append(normalize_query(section_number))

        params.append(limit)
        sql = f"""
            SELECT c.id, c.section_id, c.act_id, c.text,
                   ts_rank(c.fts, to_tsquery('simple', %s)) AS rank,
                   a.title, a.act_no, a.year, s.number, s.heading,
                   s.body, s.amendment_notes,
                   a.source_url, a.crawled_at, a.status, a.status_evidence, a.repealed_by,
                   a.repealed_by_kind
            FROM chunks c
            JOIN sections s ON s.id = c.section_id
            JOIN acts a ON a.id = c.act_id
            WHERE {' AND '.join(where_clauses)}
            ORDER BY rank DESC, c.id
            LIMIT %s
        """
        cur.execute(sql, params)
        results: list[RetrievedChunk] = []
        for row in cur.fetchall():
            (
                chunk_id, section_id, act_id, text, rank,
                title, act_no, year, sec_no, sec_heading,
                sec_body, amendment_notes,
                source_url, crawled_at, status, status_evidence, repealed_by,
                repealed_by_kind,
            ) = row
            identified = (
                True
                if status != "repeal_notice_found"
                else bool(repealed_by is not None and repealed_by_kind not in (None, "unknown"))
            )
            meta = CitationMetadata(
                chunk_id=chunk_id,
                act_id=act_id,
                act_title=title,
                act_no=act_no,
                year=year,
                section_number=sec_no,
                section_heading=sec_heading,
                section_text=sec_body,
                amendment_notes=amendment_notes,
                source_url=source_url,
                crawled_at=crawled_at,
                status=status,
                status_evidence=status_evidence,
                repealed_by=repealed_by,
                repealed_by_kind=repealed_by_kind,
                repealing_instrument_identified=identified,
            )
            results.append(
                RetrievedChunk(
                    chunk_id=chunk_id,
                    section_id=section_id,
                    act_id=act_id,
                    text=text,
                    score=float(rank),
                    fts_score=float(rank),
                    metadata=meta,
                )
            )
        return results

    def _query_dense(
        self,
        cur: psycopg.Cursor,
        qvec: Sequence[float],
        *,
        act_name: str | None = None,
        limit: int = 10,
    ) -> list[RetrievedChunk]:
        lit = _halfvec_literal(qvec)
        where_clauses = ["a.language = ANY(%s)", f"c.{_ACTIVE_EMBEDDING_COLUMN} IS NOT NULL"]
        params: list[object] = [lit, self._languages]
        if act_name:
            where_clauses.append("a.title ILIKE %s")
            params.append(f"%{act_name.strip()}%")
        params.extend([lit, limit])
        sql = f"""
            SELECT c.id, c.section_id, c.act_id, c.text,
                   1.0 - (c.{_ACTIVE_EMBEDDING_COLUMN} <=> %s::halfvec) AS rank,
                   a.title, a.act_no, a.year, s.number, s.heading,
                   s.body, s.amendment_notes,
                   a.source_url, a.crawled_at, a.status, a.status_evidence, a.repealed_by,
                   a.repealed_by_kind
            FROM chunks c
            JOIN sections s ON s.id = c.section_id
            JOIN acts a ON a.id = c.act_id
            WHERE {' AND '.join(where_clauses)}
            ORDER BY c.{_ACTIVE_EMBEDDING_COLUMN} <=> %s::halfvec, c.id
            LIMIT %s
        """
        cur.execute(sql, params)
        results: list[RetrievedChunk] = []
        for row in cur.fetchall():
            (
                chunk_id, section_id, act_id, text, rank,
                title, act_no, year, sec_no, sec_heading,
                sec_body, amendment_notes,
                source_url, crawled_at, status, status_evidence, repealed_by,
                repealed_by_kind,
            ) = row
            identified = (
                True
                if status != "repeal_notice_found"
                else bool(repealed_by is not None and repealed_by_kind not in (None, "unknown"))
            )
            meta = CitationMetadata(
                chunk_id=chunk_id,
                act_id=act_id,
                act_title=title,
                act_no=act_no,
                year=year,
                section_number=sec_no,
                section_heading=sec_heading,
                section_text=sec_body,
                amendment_notes=amendment_notes,
                source_url=source_url,
                crawled_at=crawled_at,
                status=status,
                status_evidence=status_evidence,
                repealed_by=repealed_by,
                repealed_by_kind=repealed_by_kind,
                repealing_instrument_identified=identified,
            )
            results.append(
                RetrievedChunk(
                    chunk_id=chunk_id,
                    section_id=section_id,
                    act_id=act_id,
                    text=text,
                    score=float(rank),
                    dense_score=float(rank),
                    metadata=meta,
                )
            )
        return results

    def _query_act_fallback(
        self,
        cur: psycopg.Cursor,
        act_name: str,
        *,
        limit: int = 10,
    ) -> list[RetrievedChunk]:
        sql = """
            SELECT c.id, c.section_id, c.act_id, c.text,
                   0.1::float8 AS rank,
                   a.title, a.act_no, a.year, s.number, s.heading,
                   s.body, s.amendment_notes,
                   a.source_url, a.crawled_at, a.status, a.status_evidence, a.repealed_by,
                   a.repealed_by_kind
            FROM chunks c
            JOIN sections s ON s.id = c.section_id
            JOIN acts a ON a.id = c.act_id
            WHERE a.language = ANY(%s) AND a.title ILIKE %s
            ORDER BY s.id, c.id
            LIMIT %s
        """
        cur.execute(sql, (self._languages, f"%{act_name.strip()}%", limit))
        results: list[RetrievedChunk] = []
        for row in cur.fetchall():
            (
                chunk_id, section_id, act_id, text, rank,
                title, act_no, year, sec_no, sec_heading,
                sec_body, amendment_notes,
                source_url, crawled_at, status, status_evidence, repealed_by,
                repealed_by_kind,
            ) = row
            identified = (
                True
                if status != "repeal_notice_found"
                else bool(repealed_by is not None and repealed_by_kind not in (None, "unknown"))
            )
            meta = CitationMetadata(
                chunk_id=chunk_id,
                act_id=act_id,
                act_title=title,
                act_no=act_no,
                year=year,
                section_number=sec_no,
                section_heading=sec_heading,
                section_text=sec_body,
                amendment_notes=amendment_notes,
                source_url=source_url,
                crawled_at=crawled_at,
                status=status,
                status_evidence=status_evidence,
                repealed_by=repealed_by,
                repealed_by_kind=repealed_by_kind,
                repealing_instrument_identified=identified,
            )
            results.append(
                RetrievedChunk(
                    chunk_id=chunk_id,
                    section_id=section_id,
                    act_id=act_id,
                    text=text,
                    score=float(rank),
                    metadata=meta,
                )
            )
        return results

    def retrieve(
        self,
        plan: QueryPlan,
        *,
        limit_per_list: int = 8,
        act_title: str | None = None,
        relax_act_only: bool = False,
        query_embedding: Sequence[float] | None = None,
    ) -> list[RetrievedChunk]:
        """Run FTS, dense, or RRF retrieval filtered by active index_versions and ANSWER_LANGUAGES."""
        targets = list(plan.targets)
        ranked_lists: list[list[RetrievedChunk]] = []

        if self._retrieval_mode in {"dense", "rrf"}:
            active_versions = get_active_index_versions(self._database_url)
            if not active_versions:
                raise RuntimeError(
                    "No active populated index_versions row found; refusing dense retrieval."
                )
            if query_embedding is not None:
                qvec = list(query_embedding)
            else:
                if self._embedder is None:
                    raise RuntimeError(
                        "Dense retrieval requires an embedder configured with SpendLedger pricing and key."
                    )
                qvec = self._embedder.embed_query(plan.standalone_query)
        else:
            qvec = None

        with psycopg.connect(self._database_url, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                if act_title and relax_act_only:
                    ranked_lists.append(
                        self._query_act_fallback(cur, act_title, limit=limit_per_list)
                    )
                    if qvec is not None:
                        ranked_lists.append(
                            self._query_dense(cur, qvec, act_name=act_title, limit=limit_per_list)
                        )
                    return reciprocal_rank_fusion(ranked_lists)

                if self._retrieval_mode in {"fts", "rrf"}:
                    if not targets:
                        cur.execute(
                            "SELECT title FROM acts WHERE language = ANY(%s)",
                            (self._languages,),
                        )
                        known_titles = [r[0] for r in cur.fetchall()]
                        targets = extract_query_targets(
                            plan.standalone_query, known_act_titles=known_titles
                        )
                    if act_title:
                        ranked_lists.append(
                            self._query_fts(
                                cur,
                                plan.standalone_query,
                                act_name=act_title,
                                limit=limit_per_list,
                            )
                        )
                    else:
                        ranked_lists.append(
                            self._query_fts(cur, plan.standalone_query, limit=limit_per_list)
                        )
                    for target in targets:
                        target_hits = self._query_fts(
                            cur,
                            plan.standalone_query,
                            act_name=act_title or target.act_name,
                            section_number=target.section_number,
                            limit=limit_per_list,
                        )
                        if target_hits:
                            ranked_lists.append(target_hits)
                        else:
                            logger.warning(
                                "Target filter (act=%r, section=%r) matched 0 chunks; falling back to unfiltered retrieval",
                                act_title or target.act_name,
                                target.section_number,
                            )
                if qvec is not None:
                    ranked_lists.append(
                        self._query_dense(cur, qvec, act_name=act_title, limit=limit_per_list)
                    )

        return reciprocal_rank_fusion(ranked_lists)


HybridRetriever = PostgresFTSRetriever
