"""Frontier, Bloom dedup, Redis Streams backpressure, and raw page storage."""

from __future__ import annotations

import hashlib
import heapq
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from legal.core.urls import extract_domain


@dataclass
class FrontierItem:
    """Scheduled URL in a partition frontier."""

    url: str
    ready_at: float
    priority_offset: float = 0.0
    etag: str | None = None
    last_modified: str | None = None


class RawPageStore:
    """Gitignored raw byte store keyed by SHA-256 of canonical URL."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self.root / f"{digest}.html"

    def exists(self, url: str) -> bool:
        return self.path_for(url).exists()

    def save(self, url: str, raw_bytes: bytes) -> tuple[Path, str]:
        path = self.path_for(url)
        tmp_path = path.with_suffix(".tmp")
        tmp_path.write_bytes(raw_bytes)
        tmp_path.replace(path)
        content_hash = hashlib.sha256(raw_bytes).hexdigest()
        return path, content_hash


class CrawlStateBackend(Protocol):
    """Abstraction over Redis (or in-memory test backend) for frontier, Bloom, and Streams."""

    async def schedule(self, partition: str, url: str, ready_at: float) -> None: ...
    async def pop_ready(self, partition: str, now: float, *, lease_seconds: float = 30.0) -> str | None: ...
    async def ack_inflight(self, partition: str, url: str) -> None: ...
    async def reclaim_expired(self, partition: str, now: float) -> int: ...
    async def reclaim_dead_worker_detailed(
        self, dead_partition: str, ring: Any, now: float
    ) -> tuple[int, int]: ...
    async def reclaim_dead_worker(self, dead_partition: str, ring: Any, now: float) -> int: ...
    async def heartbeat(
        self, worker_id: str, now: float, *, ttl_seconds: float = 2.0
    ) -> None: ...
    async def live_workers(self, now: float) -> list[str]: ...
    async def dead_workers(self, now: float) -> list[str]: ...
    async def queue_length(self, partition: str) -> int: ...
    async def inflight_length(self, partition: str) -> int: ...
    async def mark_seen(self, url: str) -> bool: ...
    async def is_seen(self, url: str) -> bool: ...
    async def publish_fetched(self, payload: dict[str, str]) -> str: ...
    async def stream_length(self) -> int: ...
    async def get_meta(self, url: str) -> dict[str, str]: ...
    async def set_meta(self, url: str, meta: dict[str, str]) -> None: ...


class InMemoryCrawlBackend:
    """Deterministic in-memory frontier, seen filter, and bounded stream for offline tests."""

    def __init__(self, *, stream_maxlen: int = 1000) -> None:
        self._heaps: dict[str, list[tuple[float, str]]] = {}
        self._queued: dict[str, set[str]] = {}
        self._inflight: dict[str, dict[str, float]] = {}
        self._known_workers: set[str] = set()
        self._heartbeats: dict[str, float] = {}
        self._seen: set[str] = set()
        self._stream: list[tuple[str, dict[str, str]]] = []
        self._stream_maxlen = stream_maxlen
        self._meta: dict[str, dict[str, str]] = {}

    async def schedule(self, partition: str, url: str, ready_at: float) -> None:
        q = self._queued.setdefault(partition, set())
        if url in q:
            return
        q.add(url)
        heap = self._heaps.setdefault(partition, [])
        heapq.heappush(heap, (ready_at, url))

    async def pop_ready(
        self, partition: str, now: float, *, lease_seconds: float = 30.0
    ) -> str | None:
        heap = self._heaps.get(partition)
        if not heap:
            return None
        ready_at, _ = heap[0]
        if ready_at > now:
            return None
        _, url = heapq.heappop(heap)
        self._queued[partition].discard(url)
        self._inflight.setdefault(partition, {})[url] = now + lease_seconds
        return url

    async def ack_inflight(self, partition: str, url: str) -> None:
        self._inflight.get(partition, {}).pop(url, None)

    async def reclaim_expired(self, partition: str, now: float) -> int:
        inflight = self._inflight.get(partition, {})
        expired = [u for u, exp in inflight.items() if exp <= now]
        for u in expired:
            inflight.pop(u, None)
            await self.schedule(partition, u, now)
        return len(expired)

    async def reclaim_dead_worker_detailed(
        self, dead_partition: str, ring: Any, now: float
    ) -> tuple[int, int]:
        reclaimed_inflight = 0
        reclaimed_frontier = 0
        inflight = self._inflight.pop(dead_partition, {})
        for url in list(inflight.keys()):
            owner = ring.owner(extract_domain(url))
            await self.schedule(owner, url, now)
            reclaimed_inflight += 1
        heap = self._heaps.pop(dead_partition, [])
        self._queued.pop(dead_partition, None)
        for _, url in heap:
            owner = ring.owner(extract_domain(url))
            await self.schedule(owner, url, now)
            reclaimed_frontier += 1
        self._known_workers.discard(dead_partition)
        self._heartbeats.pop(dead_partition, None)
        return reclaimed_inflight, reclaimed_frontier

    async def reclaim_dead_worker(self, dead_partition: str, ring: Any, now: float) -> int:
        inf_c, fr_c = await self.reclaim_dead_worker_detailed(dead_partition, ring, now)
        return inf_c + fr_c

    async def heartbeat(
        self, worker_id: str, now: float, *, ttl_seconds: float = 2.0
    ) -> None:
        self._known_workers.add(worker_id)
        self._heartbeats[worker_id] = now + ttl_seconds

    async def live_workers(self, now: float) -> list[str]:
        return sorted(w for w in self._known_workers if self._heartbeats.get(w, 0.0) > now)

    async def dead_workers(self, now: float) -> list[str]:
        return sorted(w for w in self._known_workers if self._heartbeats.get(w, 0.0) <= now)

    async def queue_length(self, partition: str) -> int:
        return len(self._heaps.get(partition, []))

    async def inflight_length(self, partition: str) -> int:
        return len(self._inflight.get(partition, {}))

    async def mark_seen(self, url: str) -> bool:
        already = url in self._seen
        self._seen.add(url)
        return not already

    async def is_seen(self, url: str) -> bool:
        return url in self._seen

    async def publish_fetched(self, payload: dict[str, str]) -> str:
        msg_id = f"{int(time.time() * 1000)}-{len(self._stream)}"
        self._stream.append((msg_id, payload))
        if len(self._stream) > self._stream_maxlen:
            self._stream = self._stream[-self._stream_maxlen :]
        return msg_id

    async def stream_length(self) -> int:
        return len(self._stream)

    async def get_meta(self, url: str) -> dict[str, str]:
        return dict(self._meta.get(url, {}))

    async def set_meta(self, url: str, meta: dict[str, str]) -> None:
        self._meta[url] = dict(meta)


class RedisCrawlBackend:
    """Production Redis backend using sorted sets, RedisBloom/set, and bounded Redis Streams."""

    def __init__(
        self,
        redis_client: Any,
        *,
        stream_key: str = "crawl:fetched",
        stream_maxlen: int = 1000,
        bloom_key: str = "crawl:seen_bloom",
    ) -> None:
        self.r = redis_client
        self.stream_key = stream_key
        self.stream_maxlen = stream_maxlen
        self.bloom_key = bloom_key
        self._bloom_supported: bool | None = None

    async def schedule(self, partition: str, url: str, ready_at: float) -> None:
        await self.r.zadd(f"crawl:frontier:{partition}", {url: ready_at}, nx=True)

    async def pop_ready(
        self, partition: str, now: float, *, lease_seconds: float = 30.0
    ) -> str | None:
        key = f"crawl:frontier:{partition}"
        inflight_key = f"crawl:inflight:{partition}"
        items = await self.r.zrangebyscore(key, min="-inf", max=now, start=0, num=1)
        if not items:
            return None
        url = items[0] if isinstance(items[0], str) else items[0].decode("utf-8")
        removed = await self.r.zrem(key, url)
        if not removed:
            return None
        await self.r.zadd(inflight_key, {url: now + lease_seconds})
        return url

    async def ack_inflight(self, partition: str, url: str) -> None:
        await self.r.zrem(f"crawl:inflight:{partition}", url)

    async def reclaim_expired(self, partition: str, now: float) -> int:
        inflight_key = f"crawl:inflight:{partition}"
        items = await self.r.zrangebyscore(inflight_key, min="-inf", max=now)
        reclaimed = 0
        for raw in items:
            url = raw if isinstance(raw, str) else raw.decode("utf-8")
            if await self.r.zrem(inflight_key, url):
                await self.schedule(partition, url, now)
                reclaimed += 1
        return reclaimed

    async def reclaim_dead_worker_detailed(
        self, dead_partition: str, ring: Any, now: float
    ) -> tuple[int, int]:
        reclaimed_inflight = 0
        reclaimed_frontier = 0
        for prefix in ("crawl:inflight", "crawl:frontier"):
            key = f"{prefix}:{dead_partition}"
            while True:
                items = await self.r.zrange(key, 0, 99)
                if not items:
                    break
                for raw in items:
                    url = raw if isinstance(raw, str) else raw.decode("utf-8")
                    if await self.r.zrem(key, url):
                        owner = ring.owner(extract_domain(url))
                        await self.schedule(owner, url, now)
                        if prefix == "crawl:inflight":
                            reclaimed_inflight += 1
                        else:
                            reclaimed_frontier += 1
        await self.r.srem(f"{self.bloom_key}:workers", dead_partition)
        return reclaimed_inflight, reclaimed_frontier

    async def reclaim_dead_worker(self, dead_partition: str, ring: Any, now: float) -> int:
        inf_c, fr_c = await self.reclaim_dead_worker_detailed(dead_partition, ring, now)
        return inf_c + fr_c

    async def heartbeat(
        self, worker_id: str, now: float, *, ttl_seconds: float = 2.0
    ) -> None:
        del now
        await self.r.sadd(f"{self.bloom_key}:workers", worker_id)
        await self.r.set(
            f"{self.bloom_key}:hb:{worker_id}",
            "1",
            px=max(1, int(ttl_seconds * 1000)),
        )

    async def live_workers(self, now: float) -> list[str]:
        del now
        raw_members = await self.r.smembers(f"{self.bloom_key}:workers")
        live: list[str] = []
        for raw in raw_members:
            wid = raw if isinstance(raw, str) else raw.decode("utf-8")
            if await self.r.exists(f"{self.bloom_key}:hb:{wid}"):
                live.append(wid)
        return sorted(live)

    async def dead_workers(self, now: float) -> list[str]:
        del now
        raw_members = await self.r.smembers(f"{self.bloom_key}:workers")
        dead: list[str] = []
        for raw in raw_members:
            wid = raw if isinstance(raw, str) else raw.decode("utf-8")
            if not await self.r.exists(f"{self.bloom_key}:hb:{wid}"):
                dead.append(wid)
        return sorted(dead)

    async def queue_length(self, partition: str) -> int:
        return int(await self.r.zcard(f"crawl:frontier:{partition}"))

    async def inflight_length(self, partition: str) -> int:
        return int(await self.r.zcard(f"crawl:inflight:{partition}"))

    async def mark_seen(self, url: str) -> bool:
        if self._bloom_supported is not False:
            try:
                added = await self.r.execute_command("BF.ADD", self.bloom_key, url)
                self._bloom_supported = True
                return bool(added)
            except Exception:
                self._bloom_supported = False
        return bool(await self.r.sadd(f"{self.bloom_key}:set", url))

    async def is_seen(self, url: str) -> bool:
        if self._bloom_supported is not False:
            try:
                exists = await self.r.execute_command("BF.EXISTS", self.bloom_key, url)
                self._bloom_supported = True
                return bool(exists)
            except Exception:
                self._bloom_supported = False
        return bool(await self.r.sismember(f"{self.bloom_key}:set", url))

    async def publish_fetched(self, payload: dict[str, str]) -> str:
        msg_id = await self.r.xadd(
            self.stream_key, payload, maxlen=self.stream_maxlen, approximate=True
        )
        return msg_id.decode("utf-8") if isinstance(msg_id, bytes) else str(msg_id)

    async def stream_length(self) -> int:
        return int(await self.r.xlen(self.stream_key))

    async def get_meta(self, url: str) -> dict[str, str]:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        raw = await self.r.hgetall(f"crawl:meta:{digest}")
        return {
            (k.decode() if isinstance(k, bytes) else k): (
                v.decode() if isinstance(v, bytes) else v
            )
            for k, v in raw.items()
        }

    async def set_meta(self, url: str, meta: dict[str, str]) -> None:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        if meta:
            await self.r.hset(f"crawl:meta:{digest}", mapping=meta)
