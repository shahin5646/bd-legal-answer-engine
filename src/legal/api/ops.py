"""Crawler operations router."""

from __future__ import annotations

from typing import Any

import psycopg
from fastapi import APIRouter, Request

router = APIRouter(prefix="/api/ops", tags=["ops"])


@router.get("/crawler")
async def crawler_ops(request: Request) -> dict[str, Any]:
    ops_reader = request.app.state.ops_reader
    if ops_reader is not None:
        return ops_reader()

    cfg = request.app.state.settings
    crawl_pages = 0
    acts_parsed = 0
    try:
        with psycopg.connect(cfg.database_url, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM crawl_pages")
                crawl_pages = cur.fetchone()[0]
                cur.execute("SELECT count(*) FROM acts")
                acts_parsed = cur.fetchone()[0]
    except Exception:
        pass
    return {
        "crawl_pages": crawl_pages,
        "acts_parsed": acts_parsed,
        "kill_switch": cfg.crawl_kill_switch,
        "crawl_delay_seconds": cfg.crawl_delay_seconds,
        "pages_per_sec": 0.0,
        "error_rate": 0.0,
        "queue_length": 0,
    }
