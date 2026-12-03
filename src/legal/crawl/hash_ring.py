"""Consistent hashing with virtual nodes for domain-to-worker partitioning."""

from __future__ import annotations

import bisect
import hashlib


class ConsistentHashRing:
    """Assign each domain to one worker using MD5-based virtual nodes."""

    def __init__(self, workers: list[str], *, virtual_nodes: int = 100) -> None:
        self.virtual_nodes = virtual_nodes
        self._ring: list[tuple[int, str]] = []
        self._keys: list[int] = []
        self._workers: set[str] = set()
        for w in workers:
            self.add_worker(w)

    def _hash(self, value: str) -> int:
        return int.from_bytes(hashlib.md5(value.encode("utf-8")).digest()[:8], "big")

    def add_worker(self, worker_id: str) -> None:
        """Add a worker and its virtual nodes to the ring."""
        if worker_id in self._workers:
            return
        self._workers.add(worker_id)
        for i in range(self.virtual_nodes):
            h = self._hash(f"{worker_id}#{i}")
            self._ring.append((h, worker_id))
        self._ring.sort(key=lambda item: item[0])
        self._keys = [item[0] for item in self._ring]

    def remove_worker(self, worker_id: str) -> None:
        """Remove a worker so its domains rebalance to remaining workers."""
        if worker_id not in self._workers:
            return
        self._workers.remove(worker_id)
        self._ring = [(h, w) for h, w in self._ring if w != worker_id]
        self._keys = [item[0] for item in self._ring]

    def owner(self, domain: str) -> str:
        """Return the worker ID owning ``domain``."""
        if not self._ring:
            raise RuntimeError("ConsistentHashRing has no active workers.")
        h = self._hash(domain.lower())
        idx = bisect.bisect_left(self._keys, h)
        if idx == len(self._ring):
            idx = 0
        return self._ring[idx][1]

    @property
    def workers(self) -> list[str]:
        return sorted(self._workers)
