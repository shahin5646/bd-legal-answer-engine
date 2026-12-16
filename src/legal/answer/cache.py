"""Redis exact query cache keyed on (question_norm, index_version, answer_path_version)."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from typing import Any

import redis.asyncio as redis_async

from legal.parse.bdlaws import normalize_unicode_nfc

_WS_RE = re.compile(r"\s+")


def normalize_cache_text(text: str) -> str:
    """Normalize NFC, collapse whitespace, and case-fold before cache hashing."""
    return _WS_RE.sub(" ", normalize_unicode_nfc(text)).strip().casefold()


class ExactQueryCache:
    """Exact-match Redis cache for validated answer payloads."""

    def __init__(
        self,
        client: redis_async.Redis,
        *,
        index_version: str,
        answer_path_version: str,
        ttl_seconds: int = 3600,
        query_rewrite_enabled: bool = False,
        query_rewrite_model: str = "",
        llm_model: str = "",
        crawl_version: str = "",
    ) -> None:
        self._client = client
        self._index_version = index_version
        self._answer_path_version = answer_path_version
        self._ttl_seconds = ttl_seconds
        self._query_rewrite_enabled = query_rewrite_enabled
        self._query_rewrite_model = query_rewrite_model.strip()
        self._llm_model = llm_model.strip() or "default"
        self._crawl_version = crawl_version.strip() or "crawl_v1"

    def make_key(self, question_norm: str, *, allow_repealed: bool = False) -> str:
        """Build deterministic cache key."""
        folded = normalize_cache_text(question_norm)
        digest = hashlib.sha256(folded.encode("utf-8")).hexdigest()[:24]
        mode = "rep1" if allow_repealed else "rep0"
        rw_part = f"rw1:{self._query_rewrite_model or 'default'}" if self._query_rewrite_enabled else "rw0"
        return (
            f"ans_cache:{self._answer_path_version}:{self._index_version}:"
            f"{self._crawl_version}:{self._llm_model}:{rw_part}:{mode}:{digest}"
        )

    async def get(self, question_norm: str, *, allow_repealed: bool = False) -> dict[str, Any] | None:
        """Return cached answer payload dict or None on miss."""
        raw = await self._client.get(self.make_key(question_norm, allow_repealed=allow_repealed))
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        return json.loads(raw)

    async def set(
        self,
        question_norm: str,
        payload: dict[str, Any],
        *,
        allow_repealed: bool = False,
        chunk_ids: Sequence[str] | None = None,
    ) -> None:
        """Store answer payload dict with TTL and record cited chunk dependencies."""
        key = self.make_key(question_norm, allow_repealed=allow_repealed)
        await self._client.set(key, json.dumps(payload, default=str), ex=self._ttl_seconds)

        cited_ids: set[str] = set(chunk_ids or ())
        if not cited_ids:
            for sent in payload.get("sentences", []):
                for cit in sent.get("citations", []):
                    cid = cit.get("chunk_id")
                    if cid:
                        cited_ids.add(str(cid))
        for cid in cited_ids:
            dep_key = f"ans_cache_deps:{cid}"
            await self._client.sadd(dep_key, key)
            await self._client.expire(dep_key, self._ttl_seconds)

    async def invalidate_chunks(self, chunk_ids: Sequence[str]) -> int:
        """Delete cached answers that cited any of the given chunk_ids."""
        removed = 0
        for cid in chunk_ids:
            dep_key = f"ans_cache_deps:{cid}"
            members = await self._client.smembers(dep_key)
            if members:
                keys = [m.decode("utf-8") if isinstance(m, bytes) else str(m) for m in members]
                removed += int(await self._client.delete(*keys))
            await self._client.delete(dep_key)
        return removed

    async def clear_prefix(self, prefix: str = "ans_cache:") -> int:
        """Delete only keys matching prefix via SCAN (never FLUSHDB)."""
        removed = 0
        cursor: int | bytes = 0
        pattern = f"{prefix}*"
        while True:
            cursor, keys = await self._client.scan(cursor=cursor, match=pattern, count=200)
            if keys:
                removed += int(await self._client.delete(*keys))
            if not cursor or cursor == b"0":
                break
        return removed
