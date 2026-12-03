"""Async crawl worker with kill switch, politeness, conditional GET, and metrics."""

from __future__ import annotations

import logging
import re
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import httpx

from legal.core.urls import canonicalize_url, extract_domain
from legal.crawl.hash_ring import ConsistentHashRing
from legal.crawl.politeness import PolitenessManager
from legal.crawl.store import CrawlStateBackend, RawPageStore

logger = logging.getLogger(__name__)

_HREF_RE = re.compile(r'href=["\']([^"\']+)["\']', re.IGNORECASE)


@dataclass
class CrawlMetrics:
    """In-memory crawl metrics for tests and the W4 crawler ops dashboard."""

    pages_fetched: int = 0
    not_modified_304: int = 0
    robots_skips: int = 0
    seen_skips: int = 0
    backoffs: int = 0
    politeness_violations: int = 0
    reclaimed_inflight: int = 0
    reclaimed_frontier: int = 0
    errors_by_class: dict[str, int] = field(default_factory=lambda: defaultdict(int))


class CrawlWorker:
    """Polite async crawler worker operating on a consistent-hash partition."""

    def __init__(
        self,
        *,
        worker_id: str,
        ring: ConsistentHashRing,
        backend: CrawlStateBackend,
        raw_store: RawPageStore,
        politeness: PolitenessManager,
        client: httpx.AsyncClient,
        allowed_domains: set[str],
        kill_switch: Callable[[], bool] = lambda: False,
        strip_lang: bool = True,
        max_stream_backlog: int = 500,
        heartbeat_ttl_seconds: float | None = None,
        auto_reclaim: bool = False,
    ) -> None:
        self.worker_id = worker_id
        self.ring = ring
        self.backend = backend
        self.raw_store = raw_store
        self.politeness = politeness
        self.client = client
        self.allowed_domains = {d.lower() for d in allowed_domains}
        self.kill_switch = kill_switch
        self.strip_lang = strip_lang
        self.max_stream_backlog = max_stream_backlog
        self.heartbeat_ttl_seconds = heartbeat_ttl_seconds
        self.auto_reclaim = auto_reclaim
        self.metrics = CrawlMetrics()

    def _log_decision(self, *, url: str, status: int, delay: float, bytes_len: int, decision: str) -> None:
        # Never log page bodies (docs/crawl-policy.md).
        logger.info(
            "crawl url=%s status=%d delay=%.2f bytes=%d worker=%s decision=%s",
            url,
            status,
            delay,
            bytes_len,
            self.worker_id,
            decision,
        )

    async def _ensure_robots(self, domain: str, scheme: str) -> None:
        if self.politeness.get_cached_robots(domain) is not None:
            return
        robots_url = f"{scheme}://{domain}/robots.txt"
        try:
            resp = await self.client.get(robots_url, headers={"User-Agent": self.politeness.user_agent})
            self.politeness.set_robots(domain, resp.text, status_code=resp.status_code)
        except httpx.HTTPError:
            self.politeness.set_robots(domain, "", status_code=500)

    def _extract_in_scope_links(self, base_url: str, html: str) -> list[str]:
        links: list[str] = []
        for raw_href in _HREF_RE.findall(html):
            joined = urljoin(base_url, raw_href)
            norm = canonicalize_url(joined, strip_lang=self.strip_lang)
            if not norm:
                continue
            if extract_domain(norm) in self.allowed_domains:
                links.append(norm)
        return links

    async def process_one(self, url: str) -> str:
        """Process a single URL; return the decision string."""
        if self.kill_switch():
            self._log_decision(url=url, status=0, delay=0.0, bytes_len=0, decision="kill_switch")
            return "kill_switch"

        norm_url = canonicalize_url(url, strip_lang=self.strip_lang)
        if not norm_url:
            return "invalid_url"

        domain = extract_domain(norm_url)
        if domain not in self.allowed_domains:
            self._log_decision(url=norm_url, status=0, delay=0.0, bytes_len=0, decision="out_of_scope")
            return "out_of_scope"

        owner = self.ring.owner(domain)
        if owner != self.worker_id:
            await self.backend.schedule(owner, norm_url, time.monotonic())
            return "reassigned"

        blocked, reason = self.politeness.is_blocked(domain)
        if blocked:
            self._log_decision(url=norm_url, status=0, delay=0.0, bytes_len=0, decision=reason or "blocked")
            return reason or "blocked"

        if await self.backend.stream_length() >= self.max_stream_backlog:
            await self.backend.schedule(self.worker_id, norm_url, time.monotonic() + 1.0)
            return "backpressure"

        meta = await self.backend.get_meta(norm_url)
        has_conditional = bool(meta.get("etag") or meta.get("last_modified"))
        if await self.backend.is_seen(norm_url) and self.raw_store.exists(norm_url) and not has_conditional:
            self.metrics.seen_skips += 1
            self._log_decision(url=norm_url, status=0, delay=0.0, bytes_len=0, decision="skipped_seen")
            return "skipped_seen"

        scheme = urlparse(norm_url).scheme
        await self._ensure_robots(domain, scheme)
        if not self.politeness.is_allowed(domain, norm_url):
            self.metrics.robots_skips += 1
            self._log_decision(url=norm_url, status=0, delay=0.0, bytes_len=0, decision="skipped_robots")
            return "skipped_robots"

        headers = {"User-Agent": self.politeness.user_agent}
        if meta.get("etag"):
            headers["If-None-Match"] = meta["etag"]
        if meta.get("last_modified"):
            headers["If-Modified-Since"] = meta["last_modified"]

        st = self.politeness.domain_state(domain)
        async with st.lock:
            await self.politeness.wait_turn(domain)
            delay_used = self.politeness.effective_delay(domain)
            try:
                resp = await self.client.get(norm_url, headers=headers)
            except httpx.HTTPError as exc:
                self.politeness.mark_request_done(domain)
                self.metrics.errors_by_class[type(exc).__name__] += 1
                backoff = self.politeness.record_failure(domain, 503)
                self.metrics.backoffs += 1
                await self.backend.schedule(self.worker_id, norm_url, time.monotonic() + backoff)
                self._log_decision(url=norm_url, status=0, delay=backoff, bytes_len=0, decision="backed_off")
                return "backed_off"
            self.politeness.mark_request_done(domain)

        if resp.status_code == 304:
            self.politeness.record_success(domain)
            self.metrics.not_modified_304 += 1
            await self.backend.mark_seen(norm_url)
            self._log_decision(url=norm_url, status=304, delay=delay_used, bytes_len=0, decision="not_modified")
            return "not_modified"

        if resp.status_code in (403, 429) or resp.status_code >= 500:
            self.metrics.errors_by_class[f"http_{resp.status_code}"] += 1
            backoff = self.politeness.record_failure(domain, resp.status_code)
            if resp.status_code == 403:
                self._log_decision(url=norm_url, status=403, delay=0.0, bytes_len=0, decision="stopped_403")
                return "stopped_403"
            self.metrics.backoffs += 1
            await self.backend.schedule(self.worker_id, norm_url, time.monotonic() + backoff)
            self._log_decision(
                url=norm_url, status=resp.status_code, delay=backoff, bytes_len=0, decision="backed_off"
            )
            return "backed_off"

        if resp.status_code != 200:
            self.metrics.errors_by_class[f"http_{resp.status_code}"] += 1
            self._log_decision(
                url=norm_url, status=resp.status_code, delay=delay_used, bytes_len=len(resp.content), decision="http_error"
            )
            return f"http_{resp.status_code}"

        self.politeness.record_success(domain)
        self.metrics.pages_fetched += 1
        raw_path, content_hash = self.raw_store.save(norm_url, resp.content)

        await self.backend.publish_fetched(
            {
                "url": norm_url,
                "domain": domain,
                "raw_path": str(raw_path),
                "content_hash": content_hash,
            }
        )
        await self.backend.mark_seen(norm_url)

        new_meta: dict[str, str] = {"content_hash": content_hash}
        if resp.headers.get("etag"):
            new_meta["etag"] = resp.headers["etag"]
        if resp.headers.get("last_modified"):
            new_meta["last_modified"] = resp.headers["last_modified"]
        await self.backend.set_meta(norm_url, new_meta)

        # Decode text best-effort for link discovery only
        html_text = resp.text
        for child_url in self._extract_in_scope_links(norm_url, html_text):
            if not await self.backend.is_seen(child_url):
                child_owner = self.ring.owner(extract_domain(child_url))
                await self.backend.schedule(child_owner, child_url, time.monotonic())

        self._log_decision(
            url=norm_url,
            status=200,
            delay=delay_used,
            bytes_len=len(resp.content),
            decision="fetched",
        )
        return "fetched"

    async def sync_membership_and_reclaim(self) -> None:
        """Refresh worker heartbeat, rebuild consistent hash ring, and reclaim dead workers."""
        if self.heartbeat_ttl_seconds is None:
            return
        now = time.monotonic()
        await self.backend.heartbeat(
            self.worker_id, now, ttl_seconds=self.heartbeat_ttl_seconds
        )
        live = await self.backend.live_workers(now)
        if live:
            self.ring = ConsistentHashRing(live)
        if not self.auto_reclaim:
            return
        for dead_wid in await self.backend.dead_workers(now):
            if dead_wid == self.worker_id:
                continue
            inf_c, fr_c = await self.backend.reclaim_dead_worker_detailed(
                dead_wid, self.ring, now
            )
            self.metrics.reclaimed_inflight += inf_c
            self.metrics.reclaimed_frontier += fr_c

    async def run_until_empty(self, *, max_steps: int = 200) -> list[str]:
        """Drain ready URLs for this worker's partition until empty, killed, or max_steps."""
        decisions: list[str] = []
        await self.sync_membership_and_reclaim()
        await self.backend.reclaim_expired(self.worker_id, time.monotonic())
        for _ in range(max_steps):
            if self.kill_switch():
                decisions.append("kill_switch")
                break
            await self.sync_membership_and_reclaim()
            url = await self.backend.pop_ready(self.worker_id, time.monotonic())
            if url is None:
                break
            decision = await self.process_one(url)
            if decision != "kill_switch":
                await self.backend.ack_inflight(self.worker_id, url)
            decisions.append(decision)
        return decisions
