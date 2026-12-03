"""End-to-end answer path orchestrator (W3a Part 1)."""

from __future__ import annotations

import inspect
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from legal.answer.act_catalog import (
    DEFAULT_ACT_CATALOG,
    CatalogAct,
    load_catalog_from_db,
    resolve_act,
)
from legal.answer.cache import ExactQueryCache
from legal.answer.fixed_texts import (
    FIXED_TEXT_BANGLA_ONLY_EN_V1,
    FIXED_TEXT_NOT_IN_INDEX,
    NOT_LEGAL_ADVICE_LINE,
    format_repeal_text,
)
from legal.answer.interfaces import ANSWER_PATH_VERSION, LLMProtocol
from legal.answer.normalizer import is_bangla_query, is_elliptical_followup, rewrite_followup
from legal.answer.query_rewrite import RewriteResult, rewrite_query
from legal.answer.retrieval import (
    PostgresFTSRetriever,
    apply_status_filter,
    reciprocal_rank_fusion,
    rerank_with_fallback,
)
from legal.answer.schemas import AskRequest, CitationMetadata, QueryPlan, RetrievedChunk
from legal.answer.validator import ValidatedSentence, validate_stream
from legal.core.boundaries import check_query_boundary
from legal.core.config import Settings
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
    ) -> None:
        self._retriever = retriever
        self._llm = llm
        self._cache = cache
        self._reranker = reranker
        self._catalog: tuple[CatalogAct, ...] = (
            tuple(catalog) if catalog is not None else DEFAULT_ACT_CATALOG
        )
        self._rewriter = rewriter
        self._sanitizer = InputSanitizer()

    def _retrieve_for_act(
        self,
        plan: QueryPlan,
        *,
        act_title: str | None = None,
        relax_act_only: bool = False,
    ) -> list[RetrievedChunk]:
        sig = inspect.signature(self._retriever.retrieve)
        kwargs: dict[str, Any] = {}
        if "act_title" in sig.parameters:
            kwargs["act_title"] = act_title
        if "relax_act_only" in sig.parameters:
            kwargs["relax_act_only"] = relax_act_only
        return self._retriever.retrieve(plan, **kwargs)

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

        question_norm = rewrite_followup(req.question, req.history)

        if self._cache is not None:
            try:
                cached = await self._cache.get(question_norm, allow_repealed=req.allow_repealed)
                if cached is not None:
                    return AnswerOutcome.from_cache_dict(cached)
            except Exception:
                logger.warning("ExactQueryCache get failed; continuing uncached", exc_info=True)

        resolution = resolve_act(req.question, self._catalog)
        if resolution is None and question_norm != req.question:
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
            if act.status == "repealed" and not req.allow_repealed:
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

        planner_history = list(req.history[-3:]) if is_elliptical_followup(req.question) else []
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

        orig_chunks = self._retrieve_for_act(plan, act_title=resolved_act_title)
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

        allow_repealed = req.allow_repealed or plan.ask_about_repeal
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
                    question_norm,
                    outcome.to_cache_dict(),
                    allow_repealed=req.allow_repealed,
                    chunk_ids=cited_ids,
                )
            except Exception:
                logger.warning("ExactQueryCache set failed", exc_info=True)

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
            )
        except Exception:
            logger.warning("ExactQueryCache unavailable; running without Redis cache", exc_info=True)

    if retriever is not None:
        active_retriever = retriever
    else:
        from pathlib import Path

        from legal.answer.embedders import OpenAIEmbedder
        from legal.core.ledger import ModelPrice, SpendLedger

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

    return AnswerPipeline(
        retriever=active_retriever,
        llm=active_llm,
        cache=active_cache,
        reranker=reranker,
        catalog=catalog,
        rewriter=rewriter_fn,
    )
