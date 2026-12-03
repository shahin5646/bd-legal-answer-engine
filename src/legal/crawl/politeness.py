"""robots.txt caching, per-domain delay lock, exponential backoff, and circuit breaker."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from urllib.robotparser import RobotFileParser


@dataclass
class CachedRobots:
    """Cached robots.txt rules with TTL."""

    parser: RobotFileParser
    crawl_delay: float | None
    fetched_at: float


@dataclass
class DomainState:
    """Per-domain politeness, failure counter, and circuit-breaker state."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_request_at: float = 0.0
    consecutive_failures: int = 0
    paused_until: float = 0.0
    hard_stopped: bool = False


class PolitenessManager:
    """Enforce robots.txt, per-domain delay, 1 in-flight request, backoff, and circuit breaker."""

    def __init__(
        self,
        *,
        user_agent: str,
        default_delay: float = 2.2,
        robots_ttl: float = 3600.0,
        max_backoff: float = 60.0,
        circuit_threshold: int = 5,
        circuit_pause_seconds: float = 900.0,
    ) -> None:
        self.user_agent = user_agent
        self.default_delay = default_delay
        self.robots_ttl = robots_ttl
        self.max_backoff = max_backoff
        self.circuit_threshold = circuit_threshold
        self.circuit_pause_seconds = circuit_pause_seconds
        self._robots: dict[str, CachedRobots] = {}
        self._domains: dict[str, DomainState] = {}

    def domain_state(self, domain: str) -> DomainState:
        return self._domains.setdefault(domain.lower(), DomainState())

    def get_cached_robots(self, domain: str, *, now: float | None = None) -> CachedRobots | None:
        entry = self._robots.get(domain.lower())
        if entry is None:
            return None
        current = now if now is not None else time.monotonic()
        if current - entry.fetched_at > self.robots_ttl:
            return None
        return entry

    def set_robots(self, domain: str, robots_txt: str, *, status_code: int) -> CachedRobots:
        parser = RobotFileParser()
        if status_code == 200 and robots_txt.strip():
            parser.parse(robots_txt.splitlines())
            delay = parser.crawl_delay(self.user_agent) or parser.crawl_delay("*")
            crawl_delay = float(delay) if delay is not None else None
        else:
            parser.allow_all = True
            crawl_delay = None
        cached = CachedRobots(parser=parser, crawl_delay=crawl_delay, fetched_at=time.monotonic())
        self._robots[domain.lower()] = cached
        return cached

    def is_allowed(self, domain: str, url: str) -> bool:
        cached = self.get_cached_robots(domain)
        if cached is None:
            return True
        return cached.parser.can_fetch(self.user_agent, url)

    def effective_delay(self, domain: str) -> float:
        cached = self.get_cached_robots(domain)
        if cached and cached.crawl_delay is not None:
            return max(self.default_delay, cached.crawl_delay)
        return self.default_delay

    def is_blocked(self, domain: str, *, now: float | None = None) -> tuple[bool, str | None]:
        st = self.domain_state(domain)
        if st.hard_stopped:
            return True, "hard_stopped_403"
        current = now if now is not None else time.monotonic()
        if current < st.paused_until:
            return True, "circuit_open"
        return False, None

    async def wait_turn(self, domain: str) -> None:
        """Sleep if needed so consecutive requests to ``domain`` respect effective_delay."""
        st = self.domain_state(domain)
        delay = self.effective_delay(domain)
        elapsed = time.monotonic() - st.last_request_at
        if st.last_request_at > 0 and elapsed < delay:
            await asyncio.sleep(delay - elapsed)

    def mark_request_done(self, domain: str) -> None:
        self.domain_state(domain).last_request_at = time.monotonic()

    def record_success(self, domain: str) -> None:
        st = self.domain_state(domain)
        st.consecutive_failures = 0

    def record_failure(self, domain: str, status_code: int) -> float:
        """Update failure state on 403/429/5xx and return backoff delay in seconds."""
        st = self.domain_state(domain)
        if status_code == 403:
            st.hard_stopped = True
            return 0.0
        st.consecutive_failures += 1
        if st.consecutive_failures >= self.circuit_threshold:
            st.paused_until = time.monotonic() + self.circuit_pause_seconds
            return self.circuit_pause_seconds
        backoff = min(self.max_backoff, self.default_delay * (2 ** (st.consecutive_failures - 1)))
        return backoff
