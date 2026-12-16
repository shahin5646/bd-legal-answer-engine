"""Unified FastAPI application with ask, ops, and health routers."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from legal.answer.pipeline import AnswerOutcome, AnswerPipeline, build_answer_pipeline
from legal.answer.schemas import FeedbackRequest
from legal.api.ask import router as ask_router
from legal.api.health import router as health_router
from legal.api.ops import router as ops_router
from legal.core.config import Settings


class SlidingWindowRateLimiter:
    """Simple per-IP sliding-window rate limiter."""

    def __init__(self, max_requests: int = 30, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] > self.window_seconds:
            q.popleft()
        if len(q) >= self.max_requests:
            return False
        q.append(now)
        return True


def create_app(
    *,
    settings: Settings | None = None,
    pipeline: AnswerPipeline | None = None,
    feedback_writer: Callable[[FeedbackRequest], None] | None = None,
    answer_writer: Callable[[AnswerOutcome, str], None] | None = None,
    ops_reader: Callable[[], dict[str, Any]] | None = None,
    clarify_fn: Callable[[str], Any] | None = None,
    rate_limit_per_min: int = 30,
) -> FastAPI:
    """Create configured FastAPI app with explicit CORS, rate limiting, and routers."""
    cfg = settings or Settings()
    app = FastAPI(title="BD Legal Answer Engine API", version="0.1.0")

    origins = [o.strip() for o in cfg.allowed_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )

    active_pipeline = pipeline
    if (
        active_pipeline is None
        and (cfg.llm_api_key or cfg.openai_api_key)
        and cfg.llm_price_input_per_1m is not None
    ):
        active_pipeline = build_answer_pipeline(cfg)

    app.state.limiter = SlidingWindowRateLimiter(max_requests=rate_limit_per_min, window_seconds=60)
    app.state.pipeline = active_pipeline
    app.state.feedback_writer = feedback_writer
    app.state.answer_writer = answer_writer
    app.state.ops_reader = ops_reader
    app.state.clarify_fn = clarify_fn
    app.state.settings = cfg

    app.include_router(health_router)
    app.include_router(ask_router)
    app.include_router(ops_router)

    return app


app = create_app()
