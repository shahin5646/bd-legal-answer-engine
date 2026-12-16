"""Statute Q&A SSE and feedback router."""

from __future__ import annotations

import hmac
import logging
from datetime import UTC, datetime
from typing import Any

import psycopg
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from legal.answer.pipeline import (
    AnswerOutcome,
    AnswerPipeline,
    clarify_for_app,
    format_sse_events,
)
from legal.answer.schemas import (
    AskRequest,
    ClarifyRequest,
    ClarifyResponse,
    ContextPreviewRequest,
    ContextPreviewResponse,
    FeedbackRequest,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["ask"])


def _persist_answer(outcome: AnswerOutcome, request: Request) -> None:
    """Persist answer outcome without letting storage errors break SSE streaming."""
    cfg = request.app.state.settings
    index_version = cfg.index_version
    answer_writer = getattr(request.app.state, "answer_writer", None)
    try:
        if answer_writer is not None:
            answer_writer(outcome, index_version)
            return

        chunk_ids: list[str] = []
        seen: set[str] = set()
        for sentence in outcome.sentences:
            for citation in sentence.citations:
                if citation.chunk_id not in seen:
                    seen.add(citation.chunk_id)
                    chunk_ids.append(citation.chunk_id)

        answer_text = (
            "\n".join(s.sentence_text for s in outcome.sentences)
            if outcome.sentences
            else (outcome.notice_text or "")
        )
        with psycopg.connect(
            cfg.answer_database_url(),
            connect_timeout=cfg.db_connect_timeout_seconds,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO answers (
                        question_norm,
                        index_version,
                        chunk_ids,
                        answer_text,
                        mode,
                        created_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        outcome.question_norm,
                        index_version,
                        chunk_ids,
                        answer_text,
                        outcome.mode,
                        datetime.now(UTC),
                    ),
                )
            conn.commit()
    except Exception:
        logger.warning("Failed to persist answer outcome for mode=%s", outcome.mode, exc_info=True)


def _require_invite_token(request: Request) -> str | None:
    """Enforce invite-only bearer auth when DEMO_INVITE_TOKENS is configured (D9, P-S2)."""
    tokens = request.app.state.settings.invite_token_set()
    if not tokens:
        return None
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Valid invite token required")
    provided = auth[7:].strip()
    if not any(hmac.compare_digest(provided, expected) for expected in tokens):
        raise HTTPException(status_code=401, detail="Valid invite token required")
    return provided


@router.post("/ask")
async def ask(req: AskRequest, request: Request) -> StreamingResponse:
    token_id = _require_invite_token(request)
    limiter = request.app.state.limiter
    client_ip = request.client.host if request.client else "unknown"
    if not limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail="Rate limit exceeded")
    if token_id is not None and not limiter.allow(f"token:{token_id}"):
        raise HTTPException(status_code=429, detail="Rate limit exceeded")

    active_pipeline: AnswerPipeline | None = request.app.state.pipeline
    if active_pipeline is None:
        raise HTTPException(status_code=503, detail="Answer pipeline not configured")

    outcome = await active_pipeline.run(req)

    async def event_stream():
        for chunk in format_sse_events(outcome):
            yield chunk

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        background=BackgroundTask(_persist_answer, outcome, request),
    )


@router.post("/context/preview", response_model=ContextPreviewResponse)
async def context_preview(req: ContextPreviewRequest, request: Request) -> ContextPreviewResponse:
    """Deterministic preview of follow-up context gating and repeal auto-detection."""
    _require_invite_token(request)
    active_pipeline: AnswerPipeline | None = request.app.state.pipeline
    if active_pipeline is None:
        raise HTTPException(status_code=503, detail="Answer pipeline not configured")
    return active_pipeline.preview_context(req)


@router.post("/clarify", response_model=ClarifyResponse)
async def clarify(req: ClarifyRequest, request: Request) -> ClarifyResponse:
    """Return up to 2 statute-narrowing HITL clarifying questions."""
    token_id = _require_invite_token(request)
    limiter = request.app.state.limiter
    client_ip = request.client.host if request.client else "unknown"
    if not limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail="Rate limit exceeded")
    if token_id is not None and not limiter.allow(f"token:{token_id}"):
        raise HTTPException(status_code=429, detail="Rate limit exceeded")

    custom_clarify = getattr(request.app.state, "clarify_fn", None)
    if custom_clarify is not None:
        return custom_clarify(req.question)

    active_pipeline: AnswerPipeline | None = request.app.state.pipeline
    catalog = active_pipeline._catalog if active_pipeline is not None else ()
    return clarify_for_app(req.question, request.app.state.settings, catalog)


@router.post("/feedback")
async def feedback(req: FeedbackRequest, request: Request) -> dict[str, Any]:
    _require_invite_token(request)
    feedback_writer = request.app.state.feedback_writer
    if feedback_writer is not None:
        feedback_writer(req)
        return {"recorded": True, "answer_id": req.answer_id, "rating": req.rating}

    cfg = request.app.state.settings
    with psycopg.connect(
        cfg.answer_database_url(),
        connect_timeout=cfg.db_connect_timeout_seconds,
    ) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO feedback (answer_id, rating, created_at) VALUES (%s, %s, %s)",
                (req.answer_id, req.rating, datetime.now(UTC)),
            )
        conn.commit()
    return {"recorded": True, "answer_id": req.answer_id, "rating": req.rating}
