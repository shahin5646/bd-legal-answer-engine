"""Health and readiness endpoints."""

from __future__ import annotations

import psycopg
import redis
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(request: Request) -> JSONResponse:
    cfg = request.app.state.settings
    pg_ok = False
    redis_ok = False
    try:
        with psycopg.connect(cfg.database_url, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                pg_ok = cur.fetchone() == (1,)
    except Exception:
        pg_ok = False

    try:
        r = redis.Redis.from_url(cfg.redis_url, socket_connect_timeout=2, socket_timeout=2)
        redis_ok = bool(r.ping())
        r.close()
    except Exception:
        redis_ok = False

    failed = [name for name, ok in (("postgres", pg_ok), ("redis", redis_ok)) if not ok]
    status_code = 200 if not failed else 503
    return JSONResponse(
        status_code=status_code,
        content={
            "ready": not failed,
            "postgres": pg_ok,
            "redis": redis_ok,
            "failed": failed,
        },
    )
