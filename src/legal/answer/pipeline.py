"""End-to-end answer path orchestrator (W3a Part 1)."""

from __future__ import annotations

import hashlib
import inspect
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from legal.answer.act_catalog import (
    DEFAULT_ACT_CATALOG,
    CatalogAct,
    detect_repeal_intent,
    load_catalog_from_db,
    resolve_act,
)
from legal.answer.cache import ExactQueryCache
from legal.answer.clarify import clarify_question, merge_clarifications
from legal.answer.fixed_texts import (
    FIXED_TEXT_BANGLA_ONLY_EN_V1,
    FIXED_TEXT_NOT_IN_INDEX,
    NOT_LEGAL_ADVICE_LINE,
    format_repeal_text,
)
from legal.answer.interfaces import ANSWER_PATH_VERSION, LLMProtocol
from legal.answer.normalizer import (
    is_bangla_query,
    is_elliptical_followup,
    names_an_act,
    rewrite_followup,
)
from legal.answer.query_rewrite import RewriteResult, rewrite_query
from legal.answer.retrieval import (
    PostgresFTSRetriever,
    apply_status_filter,
    reciprocal_rank_fusion,
    rerank_with_fallback,
)
from legal.answer.schemas import (
    AskRequest,
    CitationMetadata,
    ContextPreviewRequest,
    ContextPreviewResponse,
    QueryPlan,
    RetrievedChunk,
)
from legal.answer.semantic_cache import (
    SemanticCacheProtocol,
    SemanticQueryCache,
    build_semantic_guard_hash,
)
from legal.answer.validator import ValidatedSentence, validate_stream
from legal.core.boundaries import check_query_boundary
from legal.core.config import Settings
from legal.core.ledger import SpendLedger
from legal.core.security import InputSanitizer

logger = logging.getLogger(__name__)


def _named_act_missing_from_chunks(plan: QueryPlan, chunks: Sequence[RetrievedChunk]) -> bool:
    """Return True if QueryPlan named an Act that did not appear in any retrieved chunk."""
    named = [t.act_name.strip().lower() for t in plan.targets if t.act_name and t.act_name.strip()]
    if not named:
        return False
    titles = [c.metadata.act_title.lower() for c in chunks]
    return not any(act in title for act in named for title in titles)


def _cited_wrong_act(accepted: Sequence[ValidatedSentence], resolved_act: CatalogAct) -> bool:
    """Return True if any accepted sentence cites a chunk from a different Act."""
    expected_title = resolved_act.title.strip().lower()
    for sent in accepted:
        for cit in sent.citations:
            if resolved_act.act_id is not None and cit.act_id != resolved_act.act_id:
                return True
            if cit.act_title.strip().lower() != expected_title:
                return True
    return False


class RetrieverProtocol(Protocol):
    """Minimal retriever interface for Postgres FTS or in-memory test fakes."""

    def retrieve(self, plan: QueryPlan, *, limit_per_list: int = 8) -> list[RetrievedChunk]:
        ...


@dataclass
class AnswerOutcome:
    """Complete result of running the answer pipeline."""

    mode: str  # answered | withheld | abstained | refused
    question_norm: str
    sentences: list[ValidatedSentence] = field(default_factory=list)
    notice_text: str | None = None
    withheld_reason: str | None = None
    reason_code: str | None = None
    used_context: bool = False
    include_repealed: bool = False
    repeal_reason: str | None = None
    rewrite_used: bool = False
    rewrite_reason: str | None = None
    rewrite_text: str | None = None
    rewrite_latency_ms: float = 0.0
    rewrite_tokens_in: int = 0
    rewrite_tokens_out: int = 0
    retrieved_refs: list[tuple[str, str]] = field(default_factory=list)
    cache_hit: bool = False
    rerank_fallback: bool = True
    not_legal_advice: str = NOT_LEGAL_ADVICE_LINE

    def to_cache_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "question_norm": self.question_norm,
            "sentences": [
                {
                    "sentence_text": s.sentence_text,
                    "citations": [c.model_dump(mode="json") for c in s.citations],
                }
                for s in self.sentences
            ],
            "notice_text": self.notice_text,
            "withheld_reason": self.withheld_reason,
            "reason_code": self.reason_code,
            "used_context": self.used_context,
            "include_repealed": self.include_repealed,
            "repeal_reason": self.repeal_reason,
            "rewrite_used": self.rewrite_used,
            "rewrite_reason": self.rewrite_reason,
            "rewrite_text": self.rewrite_text,
            "rewrite_latency_ms": self.rewrite_latency_ms,
            "rewrite_tokens_in": self.rewrite_tokens_in,
            "rewrite_tokens_out": self.rewrite_tokens_out,
            "rerank_fallback": self.rerank_fallback,
            "not_legal_advice": self.not_legal_advice,
        }

    @classmethod
    def from_cache_dict(cls, data: dict[str, Any]) -> AnswerOutcome:
        sentences = [
            ValidatedSentence(
                sentence_text=s["sentence_text"],
                citations=[CitationMetadata.model_validate(c) for c in s["citations"]],
            )
            for s in data.get("sentences", [])
        ]
        return cls(
            mode=data["mode"],
            question_norm=data["question_norm"],
            sentences=sentences,
            notice_text=data.get("notice_text"),
            withheld_reason=data.get("withheld_reason"),
            reason_code=data.get("reason_code"),
            used_context=bool(data.get("used_context", False)),
            include_repealed=bool(data.get("include_repealed", False)),
            repeal_reason=data.get("repeal_reason"),
            rewrite_used=bool(data.get("rewrite_used", False)),
            rewrite_reason=data.get("rewrite_reason"),
            rewrite_text=data.get("rewrite_text"),
            rewrite_latency_ms=float(data.get("rewrite_latency_ms", 0.0)),
            rewrite_tokens_in=int(data.get("rewrite_tokens_in", 0)),
            rewrite_tokens_out=int(data.get("rewrite_tokens_out", 0)),
            cache_hit=True,
            rerank_fallback=data.get("rerank_fallback", True),
            not_legal_advice=data.get("not_legal_advice", NOT_LEGAL_ADVICE_LINE),
        )


def _resolve_crawl_version(database_url: str, fallback: str) -> str:
    """Derive a crawl version stamp from Postgres crawl_pages so re-crawls bust cache."""
    try:
        import psycopg

        with psycopg.connect(database_url, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*), COALESCE(MAX(crawled_at)::text, 'none') FROM crawl_pages"
                )
                row = cur.fetchone()
                if row is not None:
                    count, max_ts = row
                    raw = f"{count}:{max_ts}"
                    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]
                    return f"{fallback}_{digest}"
    except Exception:
        logger.debug("Could not query crawl_pages for crawl_version; using fallback", exc_info=True)
    return fallback


def _cache_lookup_key(question_norm: str, planner_history: Sequence[Any]) -> str:
    """Include a history fingerprint when elliptical follow-up history is carried."""
    if not planner_history:
        return question_norm
    serialized = "\n".join(f"{t.role}:{t.content}" for t in planner_history)
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:12]
    return f"{question_norm} ||hist:{digest}"


DEFAULT_RELEVANCE_DENSE_FLOOR = 0.62


def _below_relevance_floor(
    resolution: Any,
    chunks: Sequence[RetrievedChunk],
    dense_floor: float = DEFAULT_RELEVANCE_DENSE_FLOOR,
) -> bool:
    """Abstain before generation when no Act resolved and top dense cosine is below floor."""
    if resolution is not None:
        return False
    dense_scores = [c.dense_score for c in chunks if c.dense_score is not None]
    if not dense_scores:
        return False
    return max(dense_scores) < dense_floor


class AnswerPipeline:
    """Coordinates normalization, boundary checks, retrieval, status filter, LLM, and validation."""

    def __init__(
        self,
        *,
        retriever: RetrieverProtocol,
        llm: LLMProtocol,
        cache: ExactQueryCache | None = None,
        reranker: Callable[[list[RetrievedChunk]], list[RetrievedChunk]] | None = None,
        catalog: Sequence[CatalogAct] | None = None,
        rewriter: Callable[[str, list[str]], RewriteResult] | None = None,
        ledger: SpendLedger | None = None,
        llm_model: str = "",
        relevance_dense_floor: float = DEFAULT_RELEVANCE_DENSE_FLOOR,
        semantic_cache: SemanticCacheProtocol | None = None,
        embed_query_fn: Callable[[str], list[float]] | None = None,
        index_version: str = "",
        crawl_version: str = "",
        language: str = "en",
        clarify_merger: Callable[[str, Sequence[Any]], str] | None = None,
    ) -> None:
        self._retriever = retriever
        self._llm = llm
        self._cache = cache
        self._reranker = reranker
        self._catalog: tuple[CatalogAct, ...] = (
            tuple(catalog) if catalog is not None else DEFAULT_ACT_CATALOG
        )
        self._rewriter = rewriter
        self._ledger = ledger
        self._llm_model = llm_model
        self._relevance_dense_floor = relevance_dense_floor
        self._semantic_cache = semantic_cache
        self._embed_query_fn = embed_query_fn
        self._index_version = index_version
        self._crawl_version = crawl_version
        self._language = language
        self._clarify_merger = clarify_merger
        self._sanitizer = InputSanitizer()

    def _retrieve_for_act(
        self,
        plan: QueryPlan,
        *,
        act_title: str | None = None,
        relax_act_only: bool = False,
        query_embedding: Sequence[float] | None = None,
    ) -> list[RetrievedChunk]:
        sig = inspect.signature(self._retriever.retrieve)
        kwargs: dict[str, Any] = {}
        if "act_title" in sig.parameters:
            kwargs["act_title"] = act_title
        if "relax_act_only" in sig.parameters:
            kwargs["relax_act_only"] = relax_act_only
        if "query_embedding" in sig.parameters and query_embedding is not None:
            kwargs["query_embedding"] = query_embedding
        return self._retriever.retrieve(plan, **kwargs)

    def preview_context(self, req: ContextPreviewRequest) -> ContextPreviewResponse:
        """Deterministic context & repeal preview matching /api/ask (no LLM calls)."""
        turns_used = min(len(req.history) if req.history else len(req.history_ids), 3)
        draft = req.draft.strip()

        if draft and check_query_boundary(draft) is not None:
            return ContextPreviewResponse(
                turns_used=turns_used,
                turns_cap=3,
                carries_context=False,
                reason="boundary_refused_or_out_of_scope",
                detected_act_ids=[],
                include_repealed=req.allow_repealed,
                repeal_reason="manual_always_include" if req.allow_repealed else None,
            )

        res = resolve_act(draft, self._catalog) if draft else None
        detected_act_ids = (
            [res.act.act_id] if (res is not None and res.act.act_id is not None) else []
        )

        if turns_used == 0:
            carries_context = False
            reason = "no_history"
        elif not draft:
            carries_context = True
            reason = "awaiting_followup"
        elif is_elliptical_followup(draft) and res is None:
            carries_context = True
            reason = "elliptical_followup"
        elif res is not None or names_an_act(draft):
            carries_context = False
            reason = "names_new_act"
        else:
            carries_context = False
            reason = "standalone_query"

        auto_repeal, repeal_reason = detect_repeal_intent(draft, self._catalog)
        if not auto_repeal and carries_context and req.history:
            rewritten = rewrite_followup(draft, req.history)
            auto_repeal, repeal_reason = detect_repeal_intent(rewritten, self._catalog)
        include_repealed = req.allow_repealed or auto_repeal
        effective_reason = "manual_always_include" if req.allow_repealed else repeal_reason

        return ContextPreviewResponse(
            turns_used=turns_used,
            turns_cap=3,
            carries_context=carries_context,
            reason=reason,
            detected_act_ids=detected_act_ids,
            include_repealed=include_repealed,
            repeal_reason=effective_reason,
        )

    async def run(self, req: AskRequest) -> AnswerOutcome:
        is_safe, _ = self._sanitizer.check(req.question)
        if not is_safe:
            return AnswerOutcome(
                mode="refused",
                question_norm=req.question.strip(),
                notice_text=FIXED_TEXT_NOT_IN_INDEX,
            )

        is_mixed_bangla_en = self._rewriter is not None and any(
            "a" <= ch.lower() <= "z" for ch in req.question
        )
        if is_bangla_query(req.question) and not is_mixed_bangla_en:
            return AnswerOutcome(
                mode="refused",
                question_norm=req.question.strip(),
                notice_text=FIXED_TEXT_BANGLA_ONLY_EN_V1,
            )

        boundary_msg = check_query_boundary(req.question)
        if boundary_msg is not None:
            mode = "refused" if "can't give legal advice" in boundary_msg else "abstained"
            return AnswerOutcome(
                mode=mode,
                question_norm=req.question.strip(),
                notice_text=boundary_msg,
            )

        effective_question = req.question
        if req.clarifications:
            if self._clarify_merger is not None:
                effective_question = self._clarify_merger(req.question, req.clarifications)
            else:
                effective_question = merge_clarifications(
                    req.question, req.clarifications, catalog=self._catalog
                )

        manual_always = req.allow_repealed or req.repealed_mode == "always"
        question_norm = rewrite_followup(effective_question, req.history)
        planner_history = list(req.history[-3:]) if is_elliptical_followup(effective_question) else []
        cache_key = _cache_lookup_key(question_norm, planner_history)

        auto_repeal, repeal_reason = detect_repeal_intent(effective_question, self._catalog)
        if not auto_repeal and question_norm != effective_question:
            auto_repeal, repeal_reason = detect_repeal_intent(question_norm, self._catalog)
        effective_allow_repealed = manual_always or auto_repeal

        if self._cache is not None:
            try:
                cached = await self._cache.get(cache_key, allow_repealed=effective_allow_repealed)
                if cached is not None:
                    if self._ledger is not None:
                        self._ledger.record_zero_cost(
                            model=self._llm_model or "unknown",
                            purpose="exact_cache_hit",
                        )
                    return AnswerOutcome.from_cache_dict(cached)
            except Exception:
                logger.warning("ExactQueryCache get failed; continuing uncached", exc_info=True)

        resolution = resolve_act(effective_question, self._catalog)
        if resolution is None and question_norm != effective_question:
            resolution = resolve_act(question_norm, self._catalog)

        if resolution is not None:
            act = resolution.act
            if act.status == "not_indexed":
                return AnswerOutcome(
                    mode="abstained",
                    question_norm=question_norm,
                    notice_text=FIXED_TEXT_NOT_IN_INDEX,
                    reason_code="act_not_indexed",
                )
            if act.status == "repealed" and (not effective_allow_repealed or act.act_id is None):
                notice = act.repeal_notice or "repeal notice found"
                if act.successor_law and act.successor_law.lower() not in notice.lower():
                    notice = f"{notice} Successor law: {act.successor_law}."
                return AnswerOutcome(
                    mode="withheld",
                    question_norm=question_norm,
                    notice_text=format_repeal_text(notice),
                    withheld_reason="repealed_act_in_catalog",
                    reason_code="repealed_act",
                )

        try:
            plan = self._llm.plan_query(question_norm, planner_history)
        except Exception as exc:
            return AnswerOutcome(
                mode="withheld",
                question_norm=question_norm,
                notice_text=FIXED_TEXT_NOT_IN_INDEX,
                withheld_reason=f"llm_error:{type(exc).__name__}",
            )

        resolved_act_title = resolution.act.title if resolution is not None else None
        reason_code: str | None = None

        qvec: list[float] | None = None
        sem_guard: str | None = None
        if self._semantic_cache is not None and self._embed_query_fn is not None:
            try:
                qvec = self._embed_query_fn(plan.standalone_query)
                sem_guard = build_semantic_guard_hash(
                    plan.standalone_query,
                    resolution=resolution,
                    include_repealed=effective_allow_repealed,
                    language=plan.language or self._language,
                    llm_model=self._llm_model,
                    answer_path_version=ANSWER_PATH_VERSION,
                    index_version=self._index_version,
                    crawl_version=self._crawl_version,
                )
                sem_hit = self._semantic_cache.get(sem_guard, qvec)
                if sem_hit is not None:
                    if self._ledger is not None:
                        self._ledger.record_zero_cost(
                            model=self._llm_model or "unknown",
                            purpose="semantic_cache_hit",
                        )
                    return AnswerOutcome.from_cache_dict(sem_hit)
            except Exception:
                logger.warning("SemanticQueryCache get failed; continuing uncached", exc_info=True)

        rewrite_res: RewriteResult | None = None
        if self._rewriter is not None:
            try:
                rewrite_res = self._rewriter(
                    question_norm,
                    [t.content for t in planner_history],
                )
            except Exception as exc:
                logger.warning("Rewriter raised unexpected error; continuing with original", exc_info=True)
                rewrite_res = RewriteResult(
                    rewritten=question_norm,
                    used=False,
                    reason=f"error:{type(exc).__name__}",
                )

        orig_chunks = self._retrieve_for_act(
            plan, act_title=resolved_act_title, query_embedding=qvec
        )
        if (
            rewrite_res is not None
            and rewrite_res.used
            and rewrite_res.rewritten
            and rewrite_res.rewritten.strip() != plan.standalone_query.strip()
        ):
            rewrite_plan = QueryPlan(
                standalone_query=rewrite_res.rewritten,
                targets=plan.targets,
                ask_about_repeal=plan.ask_about_repeal,
                language=plan.language,
            )
            rewrite_chunks = self._retrieve_for_act(rewrite_plan, act_title=resolved_act_title)
            raw_chunks = reciprocal_rank_fusion([orig_chunks, rewrite_chunks])
        else:
            raw_chunks = orig_chunks

        if resolved_act_title is not None and not raw_chunks:
            reason_code = "retrieval_miss"
            logger.warning(
                "retrieval_miss: indexed act=%r returned 0 chunks; retrying filtered retrieval",
                resolved_act_title,
            )
            raw_chunks = self._retrieve_for_act(
                plan, act_title=resolved_act_title, relax_act_only=True
            )

        retrieved_refs = [
            (c.metadata.act_title, str(c.metadata.section_number)) for c in raw_chunks
        ]
        rw_used = bool(rewrite_res.used) if rewrite_res is not None else False
        rw_reason = rewrite_res.reason if rewrite_res is not None else None
        rw_text = rewrite_res.rewritten if (rewrite_res is not None and rewrite_res.used) else None
        rw_latency = rewrite_res.latency_ms if rewrite_res is not None else 0.0
        rw_tin = rewrite_res.tokens_in if rewrite_res is not None else 0
        rw_tout = rewrite_res.tokens_out if rewrite_res is not None else 0

        allow_repealed = effective_allow_repealed or plan.ask_about_repeal
        kept_chunks, repealed_dropped = apply_status_filter(
            raw_chunks, allow_repealed=allow_repealed
        )

        if not kept_chunks:
            if repealed_dropped:
                notice = repealed_dropped[0].metadata.status_evidence or "repeal notice found"
                return AnswerOutcome(
                    mode="withheld",
                    question_norm=question_norm,
                    notice_text=format_repeal_text(notice),
                    reason_code=reason_code,
                )
            if resolution is not None and resolution.act.status == "repealed":
                act = resolution.act
                notice = act.repeal_notice or "repeal notice found"
                if act.successor_law and act.successor_law.lower() not in notice.lower():
                    notice = f"{notice} Successor law: {act.successor_law}."
                return AnswerOutcome(
                    mode="withheld",
                    question_norm=question_norm,
                    notice_text=format_repeal_text(notice),
                    withheld_reason="repealed_act_in_catalog",
                    reason_code="repealed_act",
                )
            return AnswerOutcome(
                mode="abstained",
                question_norm=question_norm,
                notice_text=FIXED_TEXT_NOT_IN_INDEX,
                reason_code=reason_code,
            )

        if _below_relevance_floor(resolution, kept_chunks, self._relevance_dense_floor):
            return AnswerOutcome(
                mode="abstained",
                question_norm=question_norm,
                notice_text=FIXED_TEXT_NOT_IN_INDEX,
                reason_code="below_relevance_floor",
                retrieved_refs=retrieved_refs,
            )

        reranked, fallback_used = rerank_with_fallback(kept_chunks, self._reranker)
        try:
            payload = self._llm.generate_answer(plan.standalone_query, reranked)
        except Exception as exc:
            return AnswerOutcome(
                mode="withheld",
                question_norm=question_norm,
                notice_text=FIXED_TEXT_NOT_IN_INDEX,
                withheld_reason=f"llm_error:{type(exc).__name__}",
                rerank_fallback=fallback_used,
            )

        if payload.abstained or not payload.sentences:
            return AnswerOutcome(
                mode="abstained",
                question_norm=question_norm,
                notice_text=FIXED_TEXT_NOT_IN_INDEX,
                rerank_fallback=fallback_used,
            )

        val_res = validate_stream(
            payload.sentences,
            reranked,
            allow_repealed_citation=allow_repealed,
        )

        if val_res.repeal_intercept is not None:
            return AnswerOutcome(
                mode="withheld",
                question_norm=question_norm,
                sentences=val_res.accepted,
                notice_text=val_res.repeal_intercept,
                withheld_reason=val_res.withheld_reason,
                rerank_fallback=fallback_used,
            )

        if val_res.withheld_reason is not None and not val_res.accepted:
            if _named_act_missing_from_chunks(plan, kept_chunks):
                return AnswerOutcome(
                    mode="abstained",
                    question_norm=question_norm,
                    notice_text=FIXED_TEXT_NOT_IN_INDEX,
                    rerank_fallback=fallback_used,
                )
            return AnswerOutcome(
                mode="withheld",
                question_norm=question_norm,
                notice_text=FIXED_TEXT_NOT_IN_INDEX,
                withheld_reason=val_res.withheld_reason,
                rerank_fallback=fallback_used,
            )

        if resolution is not None and _cited_wrong_act(val_res.accepted, resolution.act):
            return AnswerOutcome(
                mode="withheld",
                question_norm=question_norm,
                notice_text=FIXED_TEXT_NOT_IN_INDEX,
                withheld_reason="wrong_act_cited",
                reason_code="wrong_act_cited",
                rerank_fallback=fallback_used,
            )

        repeal_notice_text: str | None = None
        for sent in val_res.accepted:
            for cit in sent.citations:
                if cit.status == "repeal_notice_found":
                    notice = (
                        "repeal notice found, repealing instrument not identified"
                        if (not cit.repealing_instrument_identified or cit.repealed_by_kind == "unknown")
                        else (cit.status_evidence or "repeal notice found")
                    )
                    repeal_notice_text = format_repeal_text(notice)
                    break
            if repeal_notice_text is not None:
                break

        outcome = AnswerOutcome(
            mode="answered" if val_res.withheld_reason is None else "withheld",
            question_norm=question_norm,
            sentences=val_res.accepted,
            notice_text=repeal_notice_text,
            withheld_reason=val_res.withheld_reason,
            reason_code=reason_code,
            used_context=bool(planner_history),
            include_repealed=allow_repealed,
            repeal_reason=repeal_reason if not manual_always else "manual_always_include",
            rewrite_used=rw_used,
            rewrite_reason=rw_reason,
            rewrite_text=rw_text,
            rewrite_latency_ms=rw_latency,
            rewrite_tokens_in=rw_tin,
            rewrite_tokens_out=rw_tout,
            retrieved_refs=retrieved_refs,
            rerank_fallback=fallback_used,
        )

        if self._cache is not None and outcome.mode == "answered" and val_res.withheld_reason is None:
            try:
                cited_ids = [c.chunk_id for s in val_res.accepted for c in s.citations]
                await self._cache.set(
                    cache_key,
                    outcome.to_cache_dict(),
                    allow_repealed=effective_allow_repealed,
                    chunk_ids=cited_ids,
                )
            except Exception:
                logger.warning("ExactQueryCache set failed", exc_info=True)

        if (
            self._semantic_cache is not None
            and qvec is not None
            and sem_guard is not None
            and outcome.mode == "answered"
            and val_res.withheld_reason is None
        ):
            try:
                self._semantic_cache.set(
                    sem_guard,
                    plan.standalone_query,
                    qvec,
                    outcome.to_cache_dict(),
                )
            except Exception:
                logger.warning("SemanticQueryCache set failed", exc_info=True)

        return outcome


def format_sse_events(outcome: AnswerOutcome) -> Sequence[str]:
    """Serialize an AnswerOutcome into Server-Sent Events lines."""
    import json

    events: list[str] = []
    for idx, sent in enumerate(outcome.sentences):
        data = {
            "index": idx,
            "sentence_text": sent.sentence_text,
            "citations": [c.model_dump(mode="json") for c in sent.citations],
        }
        events.append(f"event: sentence\ndata: {json.dumps(data)}\n\n")

    if outcome.notice_text is not None:
        events.append(
            f"event: notice\ndata: {json.dumps({'text': outcome.notice_text, 'mode': outcome.mode})}\n\n"
        )

    done_payload = {
        "mode": outcome.mode,
        "cache_hit": outcome.cache_hit,
        "rerank_fallback": outcome.rerank_fallback,
        "withheld_reason": outcome.withheld_reason,
        "reason_code": outcome.reason_code,
        "used_context": outcome.used_context,
        "include_repealed": outcome.include_repealed,
        "repeal_reason": outcome.repeal_reason,
        "rewrite_used": outcome.rewrite_used,
        "rewrite_reason": outcome.rewrite_reason,
        "rewrite_latency_ms": round(outcome.rewrite_latency_ms, 1),
        "not_legal_advice": outcome.not_legal_advice,
    }
    events.append(f"event: done\ndata: {json.dumps(done_payload)}\n\n")
    return events


def build_answer_pipeline(
    settings: Settings,
    *,
    llm: LLMProtocol | None = None,
    retriever: RetrieverProtocol | None = None,
    cache: ExactQueryCache | None = None,
    enable_cache: bool = True,
    reranker: Callable[[list[RetrievedChunk]], list[RetrievedChunk]] | None = None,
) -> AnswerPipeline:
    """Shared factory used by both the FastAPI app and the evaluation runner (P-E3)."""
    if llm is None:
        from legal.answer.llm import build_openai_llm

        active_llm: LLMProtocol = build_openai_llm(settings)
    else:
        active_llm = llm

    active_crawl_version = (
        _resolve_crawl_version(settings.answer_database_url(), settings.crawl_version)
        if retriever is None
        else settings.crawl_version
    )
    answer_ledger = SpendLedger(
        Path(settings.spend_ledger_path),
        prices={},
        daily_cap_usd=settings.daily_spend_cap_usd,
        balance_floor_usd=settings.spend_floor_usd,
    )

    active_cache = cache
    if active_cache is None and enable_cache and settings.redis_url:
        try:
            import redis.asyncio as redis_async

            active_cache = ExactQueryCache(
                redis_async.from_url(settings.redis_url),
                index_version=settings.index_version,
                answer_path_version=ANSWER_PATH_VERSION,
                query_rewrite_enabled=settings.query_rewrite_enabled,
                query_rewrite_model=settings.query_rewrite_model,
                llm_model=settings.llm_model,
                crawl_version=active_crawl_version,
            )
        except Exception:
            logger.warning("ExactQueryCache unavailable; running without Redis cache", exc_info=True)

    embed_query_fn: Callable[[str], list[float]] | None = None
    active_semantic_cache: SemanticCacheProtocol | None = None
    if retriever is not None:
        active_retriever = retriever
    else:
        from legal.answer.embedders import OpenAIEmbedder
        from legal.core.ledger import ModelPrice

        mode = settings.retrieval_mode.strip().lower()
        embedder = None
        if mode in {"dense", "rrf"}:
            prices = (
                {"text-embedding-3-large": ModelPrice(input_per_1m=settings.openai_embed_price_per_1m)}
                if settings.openai_embed_price_per_1m is not None
                else {}
            )
            ledger = SpendLedger(
                Path(settings.spend_ledger_path),
                prices=prices,
                daily_cap_usd=settings.daily_spend_cap_usd,
                balance_floor_usd=settings.spend_floor_usd,
            )
            embedder = OpenAIEmbedder(
                api_key=settings.openai_api_key or "",
                base_url=settings.openai_base_url or "https://api.openai.com/v1",
                ledger=ledger,
            )
            embed_query_fn = embedder.embed_query
            if enable_cache:
                active_semantic_cache = SemanticQueryCache(
                    readonly_database_url=settings.answer_database_url(),
                    writer_database_url=settings.cache_database_url(),
                )
        active_retriever = PostgresFTSRetriever(
            settings.answer_database_url(),
            languages=settings.answer_language_list(),
            retrieval_mode=mode,
            embedder=embedder,
        )
    catalog = (
        load_catalog_from_db(
            settings.answer_database_url(),
            languages=settings.answer_language_list(),
        )
        if retriever is None
        else None
    )
    active_catalog = catalog if catalog is not None else DEFAULT_ACT_CATALOG
    rewriter_fn: Callable[[str, list[str]], RewriteResult] | None = None
    if settings.query_rewrite_enabled:
        def _run_rewrite(orig: str, hist: list[str]) -> RewriteResult:
            return rewrite_query(
                orig,
                hist,
                api_key=settings.groq_api_key,
                model=settings.query_rewrite_model,
                timeout_s=settings.query_rewrite_timeout_s,
                catalog=active_catalog,
            )
        rewriter_fn = _run_rewrite

    def _clarify_merge(orig: str, clars: Sequence[Any]) -> str:
        return merge_clarifications(
            orig,
            clars,
            catalog=active_catalog,
            api_key=settings.groq_api_key,
            model=settings.clarify_model,
            timeout_s=settings.clarify_timeout_s,
        )

    return AnswerPipeline(
        retriever=active_retriever,
        llm=active_llm,
        cache=active_cache,
        reranker=reranker,
        catalog=catalog,
        rewriter=rewriter_fn,
        ledger=answer_ledger,
        llm_model=settings.llm_model,
        semantic_cache=active_semantic_cache,
        embed_query_fn=embed_query_fn,
        index_version=settings.index_version,
        crawl_version=active_crawl_version,
        language=(settings.answer_language_list()[0] if settings.answer_language_list() else "en"),
        clarify_merger=_clarify_merge if settings.groq_api_key else None,
    )


def clarify_for_app(question: str, settings: Settings, catalog: Sequence[CatalogAct]):
    """Run HITL clarification using configured Groq clarify_model."""
    return clarify_question(
        question,
        catalog=catalog,
        api_key=settings.groq_api_key,
        model=settings.clarify_model,
        timeout_s=settings.clarify_timeout_s,
    )
