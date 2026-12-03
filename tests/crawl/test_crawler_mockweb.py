"""Offline tests for Step 2 (W1b): mockweb farm + polite, restartable crawler."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
import uuid
from pathlib import Path

import httpx
import pytest
import redis.asyncio as aioredis

from legal.core.config import Settings
from legal.crawl.hash_ring import ConsistentHashRing
from legal.crawl.politeness import PolitenessManager
from legal.crawl.store import InMemoryCrawlBackend, RawPageStore, RedisCrawlBackend
from legal.crawl.worker import CrawlWorker
from mockweb.app import MOCK_DOMAINS, create_mock_farm


def test_consistent_hash_ring_rebalances_on_worker_removal() -> None:
    ring = ConsistentHashRing(["w0", "w1", "w2"])
    before = {d: ring.owner(d) for d in MOCK_DOMAINS}
    assert set(before.values()) <= {"w0", "w1", "w2"}

    ring.remove_worker("w1")
    after = {d: ring.owner(d) for d in MOCK_DOMAINS}
    assert "w1" not in after.values()
    # Domains not owned by w1 stay on their original worker
    for d, prev in before.items():
        if prev != "w1":
            assert after[d] == prev


@pytest.mark.asyncio
async def test_crawler_politeness_robots_and_part_urls(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="legal.crawl.worker")
    farm = create_mock_farm(default_crawl_delay=0.05)
    ring = ConsistentHashRing(["w0"])
    backend = InMemoryCrawlBackend()
    raw_store = RawPageStore(tmp_path / "raw")
    politeness = PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.05)

    domains = {
        "statute-hub-01.example.test",
        "statute-hub-02.example.test",
        "statute-hub-03.example.test",
    }
    for d in domains:
        await backend.schedule("w0", f"http://{d}/index.html", time.monotonic())

    transport = httpx.ASGITransport(app=farm)
    async with httpx.AsyncClient(transport=transport) as client:
        worker = CrawlWorker(
            worker_id="w0",
            ring=ring,
            backend=backend,
            raw_store=raw_store,
            politeness=politeness,
            client=client,
            allowed_domains=domains,
        )
        await worker.run_until_empty(max_steps=30)

    # Disallowed domain (03) and disallowed path (/private/secret.html on 02) were skipped
    assert worker.metrics.robots_skips >= 2
    assert len(farm.state.farm.request_times["statute-hub-03.example.test"]) == 0

    # act-367/part-415.html on hub-01 was discovered and fetched (not dropped as pagination)
    assert raw_store.exists("http://statute-hub-01.example.test/act-367/part-415.html")

    # Politeness: max 1 in-flight per domain and >= delay between consecutive requests
    for d in domains:
        assert farm.state.farm.max_in_flight[d] <= 1
        times = farm.state.farm.request_times[d]
        for t0, t1 in zip(times, times[1:], strict=False):
            assert t1 - t0 >= 0.045

    # Never log page bodies
    for rec in caplog.records:
        assert "This synthetic Act applies" not in rec.message


@pytest.mark.asyncio
async def test_restart_skips_seen_and_conditional_get_304(tmp_path: Path) -> None:
    farm = create_mock_farm(default_crawl_delay=0.01)
    ring = ConsistentHashRing(["w0"])
    backend = InMemoryCrawlBackend()
    raw_store = RawPageStore(tmp_path / "raw")
    politeness = PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.01)
    domain = "statute-hub-01.example.test"
    url = f"http://{domain}/act-details-1.html"

    transport = httpx.ASGITransport(app=farm)
    async with httpx.AsyncClient(transport=transport) as client:
        w1 = CrawlWorker(
            worker_id="w0",
            ring=ring,
            backend=backend,
            raw_store=raw_store,
            politeness=politeness,
            client=client,
            allowed_domains={domain},
        )
        assert await w1.process_one(url) == "fetched"
        # Mock farm sends ETag -> conditional GET returns 304
        assert await w1.process_one(url) == "not_modified"
        assert w1.metrics.not_modified_304 == 1

        # When no conditional headers exist (like bdlaws), restart skips already-stored URL
        await backend.set_meta(url, {})
        w2 = CrawlWorker(
            worker_id="w0",
            ring=ring,
            backend=backend,
            raw_store=raw_store,
            politeness=politeness,
            client=client,
            allowed_domains={domain},
        )
        assert await w2.process_one(url) == "skipped_seen"
        assert w2.metrics.seen_skips == 1


@pytest.mark.asyncio
async def test_429_backoff_5xx_circuit_breaker_403_and_kill_switch(tmp_path: Path) -> None:
    farm = create_mock_farm(default_crawl_delay=0.01, rate_limit_failures=2)
    ring = ConsistentHashRing(["w0"])
    backend = InMemoryCrawlBackend()
    raw_store = RawPageStore(tmp_path / "raw")
    politeness = PolitenessManager(
        user_agent="BDLegalEngineBot/0.1",
        default_delay=0.01,
        circuit_threshold=3,
        circuit_pause_seconds=30.0,
    )
    domain = "statute-hub-04.example.test"
    killed = False

    transport = httpx.ASGITransport(app=farm)
    async with httpx.AsyncClient(transport=transport) as client:
        worker = CrawlWorker(
            worker_id="w0",
            ring=ring,
            backend=backend,
            raw_store=raw_store,
            politeness=politeness,
            client=client,
            allowed_domains={domain},
            kill_switch=lambda: killed,
        )
        # 429 triggers backoff twice, then recovers on 3rd attempt
        assert await worker.process_one(f"http://{domain}/rate-limited") == "backed_off"
        assert await worker.process_one(f"http://{domain}/rate-limited") == "backed_off"
        assert await worker.process_one(f"http://{domain}/rate-limited") == "fetched"

        # 503 triggers circuit breaker after 3 consecutive failures
        for _ in range(3):
            assert await worker.process_one(f"http://{domain}/server-error") == "backed_off"
        assert await worker.process_one(f"http://{domain}/act-details-1.html") == "circuit_open"

        # 403 hard-stops a domain
        d403 = "statute-hub-05.example.test"
        ring2 = ConsistentHashRing(["w0"])
        w403 = CrawlWorker(
            worker_id="w0",
            ring=ring2,
            backend=backend,
            raw_store=raw_store,
            politeness=politeness,
            client=client,
            allowed_domains={d403},
        )
        assert await w403.process_one(f"http://{d403}/forbidden") == "stopped_403"
        assert await w403.process_one(f"http://{d403}/act-details-1.html") == "hard_stopped_403"

        # Kill switch stops immediately
        killed = True
        assert await worker.process_one(f"http://{domain}/act-details-1.html") == "kill_switch"


def test_production_default_delay_at_least_2_seconds() -> None:
    settings = Settings()
    politeness = PolitenessManager(user_agent="BDLegalEngineBot/0.1")
    assert settings.crawl_delay_seconds >= 2.0
    assert politeness.default_delay >= 2.0


@pytest.mark.asyncio
async def test_multi_worker_kill_switch_stops_all_workers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    farm = create_mock_farm(default_crawl_delay=0.05)
    workers_ids = ["w0", "w1", "w2"]
    ring = ConsistentHashRing(workers_ids)
    backend = InMemoryCrawlBackend()
    raw_store = RawPageStore(tmp_path / "raw")
    politeness = PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.05)

    # Pick one domain per worker partition, each with 3 queued URLs
    partition_domains: dict[str, str] = {}
    for d in MOCK_DOMAINS:
        owner = ring.owner(d)
        if owner not in partition_domains and d != "statute-hub-03.example.test":
            partition_domains[owner] = d
        if len(partition_domains) == 3:
            break
    assert len(partition_domains) == 3

    allowed = set(partition_domains.values())
    now = time.monotonic()
    for owner, domain in partition_domains.items():
        for i in range(1, 4):
            await backend.schedule(owner, f"http://{domain}/act-details-{i}.html", now)

    monkeypatch.setenv("CRAWL_KILL_SWITCH", "false")

    def env_kill_switch() -> bool:
        return os.environ.get("CRAWL_KILL_SWITCH", "false").lower() == "true"

    transport = httpx.ASGITransport(app=farm)
    async with httpx.AsyncClient(transport=transport) as client:
        workers = [
            CrawlWorker(
                worker_id=wid,
                ring=ring,
                backend=backend,
                raw_store=raw_store,
                politeness=politeness,
                client=client,
                allowed_domains=allowed,
                kill_switch=env_kill_switch,
            )
            for wid in workers_ids
        ]

        async def trigger_kill() -> None:
            await asyncio.sleep(0.02)
            monkeypatch.setenv("CRAWL_KILL_SWITCH", "true")

        results = await asyncio.gather(
            *(w.run_until_empty(max_steps=10) for w in workers),
            trigger_kill(),
        )

    worker_decisions = results[:3]
    for wid, decisions in zip(workers_ids, worker_decisions, strict=True):
        assert "kill_switch" in decisions
        # Each worker had 3 URLs with 0.05s delay; kill at 0.02s leaves >= 1 queued
        assert await backend.queue_length(wid) >= 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_redis_backend_frontier_bloom_stream_and_restart_persistence(tmp_path: Path) -> None:
    env_path = Path(__file__).resolve().parents[2] / ".env"
    redis_url = Settings(_env_file=env_path).redis_url if env_path.exists() else Settings().redis_url
    tag = uuid.uuid4().hex[:8]
    partition = f"audit-{tag}"
    bloom_key = f"crawl:test_bloom:{tag}"
    stream_key = f"crawl:test_stream:{tag}"

    domain = "statute-hub-01.example.test"
    url_1 = f"http://{domain}/act-details-1.html"
    url_2 = f"http://{domain}/act-details-2.html"
    meta_key_1 = f"crawl:meta:{hashlib.sha256(url_1.encode('utf-8')).hexdigest()}"
    frontier_key = f"crawl:frontier:{partition}"

    r1 = aioredis.from_url(redis_url)
    r2 = aioredis.from_url(redis_url)
    try:
        try:
            assert await r1.ping() is True
        except Exception as exc:
            pytest.skip(f"Docker Redis unavailable: {exc}")
        backend1 = RedisCrawlBackend(r1, stream_key=stream_key, bloom_key=bloom_key)

        # 1. Frontier sorted set
        now = time.monotonic()
        await backend1.schedule(partition, url_1, now - 1.0)
        await backend1.schedule(partition, url_2, now + 60.0)
        assert await backend1.queue_length(partition) == 2
        assert await backend1.pop_ready(partition, now) == url_1
        assert await backend1.queue_length(partition) == 1
        assert await backend1.pop_ready(partition, now) is None
        assert await backend1.pop_ready(partition, now + 120.0) == url_2
        assert await backend1.queue_length(partition) == 0

        # 2. Bloom filter (real RedisBloom BF.ADD / BF.EXISTS)
        bloom_probe = f"http://{domain}/bloom-probe-{tag}.html"
        assert await backend1.is_seen(bloom_probe) is False
        assert await backend1.mark_seen(bloom_probe) is True
        assert backend1._bloom_supported is True
        assert await backend1.is_seen(bloom_probe) is True
        assert await backend1.mark_seen(bloom_probe) is False

        # 3. Stream (XADD + XLEN)
        await backend1.publish_fetched({"url": bloom_probe, "domain": domain})
        assert await backend1.stream_length() == 1

        # 4. End-to-end fetch + restart persistence across a new Redis client & worker
        farm = create_mock_farm(default_crawl_delay=0.01)
        ring = ConsistentHashRing(["w0"])
        raw_store = RawPageStore(tmp_path / "raw")
        politeness = PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.01)

        transport = httpx.ASGITransport(app=farm)
        async with httpx.AsyncClient(transport=transport) as http_client:
            w1 = CrawlWorker(
                worker_id="w0",
                ring=ring,
                backend=backend1,
                raw_store=raw_store,
                politeness=politeness,
                client=http_client,
                allowed_domains={domain},
            )
            assert await w1.process_one(url_1) == "fetched"
            assert await backend1.stream_length() == 2

            # Simulate restart with a brand-new Redis client, backend, and worker:
            # (a) with ETag metadata persisted in Redis -> 304 not_modified
            backend2 = RedisCrawlBackend(r2, stream_key=stream_key, bloom_key=bloom_key)
            w2 = CrawlWorker(
                worker_id="w0",
                ring=ring,
                backend=backend2,
                raw_store=raw_store,
                politeness=politeness,
                client=http_client,
                allowed_domains={domain},
            )
            assert await w2.process_one(url_1) == "not_modified"

            # (b) without conditional headers (like bdlaws) -> skipped_seen from RedisBloom + RawPageStore
            await r2.delete(meta_key_1)
            assert await w2.process_one(url_1) == "skipped_seen"
            assert w2.metrics.seen_skips == 1
    finally:
        try:
            await r1.delete(frontier_key, bloom_key, f"{bloom_key}:set", stream_key, meta_key_1)
        except Exception:
            pass
        await r1.aclose()
        await r2.aclose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_redis_multi_worker_kill_switch_stops_all_workers(tmp_path: Path) -> None:
    """Two Redis-backed workers share a Redis kill-switch key and stop mid-crawl."""
    import redis as sync_redis

    env_path = Path(__file__).resolve().parents[2] / ".env"
    redis_url = Settings(_env_file=env_path).redis_url if env_path.exists() else Settings().redis_url
    tag = uuid.uuid4().hex[:8]
    kill_key = f"crawl:test_kill:{tag}"
    bloom_key = f"crawl:test_kill_bloom:{tag}"
    stream_key = f"crawl:test_kill_stream:{tag}"

    r_async = aioredis.from_url(redis_url)
    r_sync = sync_redis.Redis.from_url(redis_url)
    try:
        try:
            assert await r_async.ping() is True
        except Exception as exc:
            pytest.skip(f"Docker Redis unavailable: {exc}")

        await r_async.set(kill_key, "0")
        farm = create_mock_farm(default_crawl_delay=0.05)
        workers_ids = [f"{tag}:w0", f"{tag}:w1"]
        ring = ConsistentHashRing(workers_ids)
        backend = RedisCrawlBackend(r_async, stream_key=stream_key, bloom_key=bloom_key)
        raw_store = RawPageStore(tmp_path / "raw_redis_kill")
        politeness = PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.05)

        partition_domains: dict[str, str] = {}
        for d in MOCK_DOMAINS:
            owner = ring.owner(d)
            if owner not in partition_domains and d != "statute-hub-03.example.test":
                partition_domains[owner] = d
            if len(partition_domains) == 2:
                break
        assert len(partition_domains) == 2

        allowed = set(partition_domains.values())
        now = time.monotonic()
        for owner, domain in partition_domains.items():
            for i in range(1, 5):
                await backend.schedule(owner, f"http://{domain}/act-details-{i}.html", now)

        def redis_kill_switch() -> bool:
            return r_sync.get(kill_key) == b"1"

        requests_at_kill: list[int] = []
        transport = httpx.ASGITransport(app=farm)
        async with httpx.AsyncClient(transport=transport) as client:
            workers = [
                CrawlWorker(
                    worker_id=wid,
                    ring=ring,
                    backend=backend,
                    raw_store=raw_store,
                    politeness=politeness,
                    client=client,
                    allowed_domains=allowed,
                    kill_switch=redis_kill_switch,
                )
                for wid in workers_ids
            ]

            async def trigger_kill() -> None:
                await asyncio.sleep(0.03)
                await r_async.set(kill_key, "1")
                await asyncio.sleep(0.08)
                requests_at_kill.append(sum(w.metrics.pages_fetched for w in workers))

            results = await asyncio.gather(
                *(w.run_until_empty(max_steps=10) for w in workers),
                trigger_kill(),
            )

        for wid, decisions in zip(workers_ids, results[:2], strict=True):
            assert "kill_switch" in decisions
            assert await backend.queue_length(wid) >= 1

        total_fetched_after = sum(w.metrics.pages_fetched for w in workers)
        assert total_fetched_after == requests_at_kill[0]
        assert total_fetched_after < 8
    finally:
        try:
            keys_to_del = [
                kill_key,
                bloom_key,
                f"{bloom_key}:set",
                stream_key,
                f"crawl:frontier:{tag}:w0",
                f"crawl:frontier:{tag}:w1",
            ]
            for _owner, domain in (partition_domains.items() if "partition_domains" in locals() else []):
                for i in range(1, 5):
                    u = f"http://{domain}/act-details-{i}.html"
                    keys_to_del.append(f"crawl:meta:{hashlib.sha256(u.encode('utf-8')).hexdigest()}")
            await r_async.delete(*keys_to_del)
        except Exception:
            pass
        await r_async.aclose()
        r_sync.close()


@pytest.mark.asyncio
async def test_three_worker_50_domain_load_and_kill_rebalance(tmp_path: Path) -> None:
    """Run 3 workers across all 50 mock domains, kill w2 mid-crawl, rebalance, assert 0 violations."""
    from mockweb.app import MOCK_DOMAINS

    delay = 0.05
    farm = create_mock_farm(default_crawl_delay=delay, slow_delay=0.05, rate_limit_failures=1)
    backend = InMemoryCrawlBackend()
    raw_store = RawPageStore(tmp_path / "raw")
    politeness = PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=delay)
    ring_3 = ConsistentHashRing(["w0", "w1", "w2"])

    all_urls = [
        f"http://{domain}/act-details-{i}.html"
        for domain in MOCK_DOMAINS
        for i in range(1, 5)
    ]
    for url in all_urls:
        owner = ring_3.owner(url)
        await backend.schedule(owner, url, 0.0)

    assert await backend.queue_length("w2") > 0
    transport = httpx.ASGITransport(app=farm)

    async with httpx.AsyncClient(transport=transport) as client:
        workers_3 = [
            CrawlWorker(
                worker_id=wid,
                ring=ring_3,
                backend=backend,
                raw_store=raw_store,
                politeness=politeness,
                client=client,
                allowed_domains=set(MOCK_DOMAINS),
            )
            for wid in ("w0", "w1", "w2")
        ]
        # Phase 1: run 10 steps on each of the 3 workers
        await asyncio.gather(*(w.run_until_empty(max_steps=10) for w in workers_3))

        # Kill w2 and rebalance its remaining frontier onto w0 / w1
        ring_2 = ConsistentHashRing(["w0", "w1"])
        rebalanced = 0
        while True:
            rem_url = await backend.pop_ready("w2", time.monotonic() + 10_000.0)
            if rem_url is None:
                break
            await backend.schedule(ring_2.owner(rem_url), rem_url, 0.0)
            rebalanced += 1
        assert rebalanced > 0
        assert await backend.queue_length("w2") == 0

        # Phase 2: remaining 2 workers drain all queues (waiting briefly for any per-domain delay)
        workers_2 = [
            CrawlWorker(
                worker_id=wid,
                ring=ring_2,
                backend=backend,
                raw_store=raw_store,
                politeness=politeness,
                client=client,
                allowed_domains=set(MOCK_DOMAINS),
            )
            for wid in ("w0", "w1")
        ]
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            await asyncio.gather(*(w.run_until_empty(max_steps=300) for w in workers_2))
            if (await backend.queue_length("w0")) == 0 and (await backend.queue_length("w1")) == 0:
                break
            await asyncio.sleep(0.05)

    # Zero politeness violations across all 50 domains
    assert await backend.queue_length("w0") == 0
    assert await backend.queue_length("w1") == 0
    assert await backend.queue_length("w2") == 0

    for domain in MOCK_DOMAINS:
        assert farm.state.farm.max_in_flight[domain] <= 1
        times = farm.state.farm.request_times[domain]
        for prev, curr in zip(times, times[1:], strict=False):
            assert (curr - prev) >= delay * 0.85

    total_fetched = sum(w.metrics.pages_fetched for w in (*workers_3, *workers_2))
    assert total_fetched >= 180
    assert sum(w.metrics.seen_skips for w in (*workers_3, *workers_2)) == 0


@pytest.mark.integration
@pytest.mark.asyncio
async def test_redis_three_worker_50_domain_load_and_kill_rebalance(tmp_path: Path) -> None:
    """Redis-backed 3 async workers in 1 process across 50 mock domains with kill/rebalance."""
    from mockweb.app import MOCK_DOMAINS

    env_path = Path(__file__).resolve().parents[2] / ".env"
    redis_url = Settings(_env_file=env_path).redis_url if env_path.exists() else Settings().redis_url
    tag = uuid.uuid4().hex[:8]
    bloom_key = f"crawl:test_bloom:{tag}"
    stream_key = f"crawl:test_stream:{tag}"

    r_async = aioredis.from_url(redis_url)
    try:
        try:
            assert await r_async.ping() is True
        except Exception as exc:
            pytest.skip(f"Docker Redis unavailable: {exc}")

        delay = 0.05
        farm = create_mock_farm(default_crawl_delay=delay, slow_delay=0.05, rate_limit_failures=1)
        backend = RedisCrawlBackend(r_async, stream_key=stream_key, bloom_key=bloom_key)
        raw_store = RawPageStore(tmp_path / "raw")
        politeness = PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=delay)

        wids_3 = [f"{tag}:w0", f"{tag}:w1", f"{tag}:w2"]
        ring_3 = ConsistentHashRing(wids_3)

        all_urls = [
            f"http://{domain}/act-details-{i}.html"
            for domain in MOCK_DOMAINS
            for i in range(1, 5)
        ]
        for url in all_urls:
            await backend.schedule(ring_3.owner(url), url, 0.0)

        assert await backend.queue_length(wids_3[2]) > 0
        transport = httpx.ASGITransport(app=farm)

        async with httpx.AsyncClient(transport=transport) as client:
            workers_3 = [
                CrawlWorker(
                    worker_id=wid,
                    ring=ring_3,
                    backend=backend,
                    raw_store=raw_store,
                    politeness=politeness,
                    client=client,
                    allowed_domains=set(MOCK_DOMAINS),
                )
                for wid in wids_3
            ]
            await asyncio.gather(*(w.run_until_empty(max_steps=10) for w in workers_3))

            wids_2 = [wids_3[0], wids_3[1]]
            ring_2 = ConsistentHashRing(wids_2)
            rebalanced = 0
            while True:
                rem_url = await backend.pop_ready(wids_3[2], time.monotonic() + 10_000.0)
                if rem_url is None:
                    break
                await backend.schedule(ring_2.owner(rem_url), rem_url, 0.0)
                rebalanced += 1
            assert rebalanced > 0
            assert await backend.queue_length(wids_3[2]) == 0

            workers_2 = [
                CrawlWorker(
                    worker_id=wid,
                    ring=ring_2,
                    backend=backend,
                    raw_store=raw_store,
                    politeness=politeness,
                    client=client,
                    allowed_domains=set(MOCK_DOMAINS),
                )
                for wid in wids_2
            ]
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                await asyncio.gather(*(w.run_until_empty(max_steps=300) for w in workers_2))
                if (
                    await backend.queue_length(wids_2[0]) == 0
                    and await backend.queue_length(wids_2[1]) == 0
                ):
                    break
                await asyncio.sleep(0.05)

        assert await backend.queue_length(wids_2[0]) == 0
        assert await backend.queue_length(wids_2[1]) == 0
        assert await backend.queue_length(wids_3[2]) == 0

        for domain in MOCK_DOMAINS:
            assert farm.state.farm.max_in_flight[domain] <= 1
            times = farm.state.farm.request_times[domain]
            for prev, curr in zip(times, times[1:], strict=False):
                assert (curr - prev) >= delay * 0.85

        total_fetched = sum(w.metrics.pages_fetched for w in (*workers_3, *workers_2))
        assert total_fetched >= 180
        assert sum(w.metrics.seen_skips for w in (*workers_3, *workers_2)) == 0
    finally:
        try:
            keys_to_del = [
                bloom_key,
                f"{bloom_key}:set",
                stream_key,
                f"crawl:frontier:{tag}:w0",
                f"crawl:frontier:{tag}:w1",
                f"crawl:frontier:{tag}:w2",
            ]
            for domain in MOCK_DOMAINS:
                for i in range(1, 5):
                    u = f"http://{domain}/act-details-{i}.html"
                    keys_to_del.append(f"crawl:meta:{hashlib.sha256(u.encode('utf-8')).hexdigest()}")
            await r_async.delete(*keys_to_del)
        except Exception:
            pass
        await r_async.aclose()


@pytest.mark.asyncio
async def test_dead_worker_reclaim_recovers_inflight_and_queued_with_negative_control(
    tmp_path: Path,
) -> None:
    """Reclaim recovers both in-flight lease and queued URLs without duplicates or delay violations."""
    from mockweb.app import MOCK_DOMAINS

    delay = 0.02
    farm = create_mock_farm(default_crawl_delay=delay, slow_delay=0.01, rate_limit_failures=0)
    backend = InMemoryCrawlBackend()
    raw_store = RawPageStore(tmp_path / "raw")
    politeness = PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=delay)

    wids_3 = ["w0", "w1", "w2"]
    ring_3 = ConsistentHashRing(wids_3)
    domains = [d for d in MOCK_DOMAINS if d != "statute-hub-03.example.test"][:9]
    urls = [f"http://{d}/act-details-{i}.html" for d in domains for i in (1, 2)]
    for u in urls:
        await backend.schedule(ring_3.owner(u.split("/")[2]), u, 0.0)

    # Simulate w2 popping an item into in-flight and dying before ack_inflight
    inflight_url = await backend.pop_ready("w2", time.monotonic())
    if inflight_url is None:
        # Ensure w2 has at least one item
        await backend.schedule("w2", urls[0], 0.0)
        inflight_url = await backend.pop_ready("w2", time.monotonic())
    assert inflight_url is not None

    # Negative control: with reclaim disabled, w2 has stranded items (> 0)
    stranded = await backend.inflight_length("w2") + await backend.queue_length("w2")
    assert stranded > 0

    ring_2 = ConsistentHashRing(["w0", "w1"])
    reclaimed = await backend.reclaim_dead_worker("w2", ring_2, time.monotonic())
    assert reclaimed == stranded
    assert await backend.inflight_length("w2") == 0
    assert await backend.queue_length("w2") == 0

    transport = httpx.ASGITransport(app=farm)
    async with httpx.AsyncClient(transport=transport) as client:
        workers_2 = [
            CrawlWorker(
                worker_id=wid,
                ring=ring_2,
                backend=backend,
                raw_store=raw_store,
                politeness=politeness,
                client=client,
                allowed_domains=set(domains),
            )
            for wid in ("w0", "w1")
        ]
        await asyncio.gather(*(w.run_until_empty(max_steps=100) for w in workers_2))

    assert await backend.queue_length("w0") == 0
    assert await backend.queue_length("w1") == 0
    assert await backend.inflight_length("w0") == 0
    assert await backend.inflight_length("w1") == 0
    assert await backend.stream_length() == len(urls)
    assert sum(w.metrics.pages_fetched for w in workers_2) == len(urls)
    for d in domains:
        assert farm.state.farm.max_in_flight[d] <= 1


@pytest.mark.asyncio
async def test_publish_fetched_before_mark_seen_prevents_unstreamed_saved_page(
    tmp_path: Path,
) -> None:
    """If a worker dies after raw_store.save() before publish_fetched(), reclaim still publishes."""
    farm = create_mock_farm(default_crawl_delay=0.01, slow_delay=0.01, rate_limit_failures=0)
    backend = InMemoryCrawlBackend()
    raw_store = RawPageStore(tmp_path / "raw")
    politeness = PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.01)
    url = "http://statute-hub-04.example.test/act-details-1.html"
    ring_1 = ConsistentHashRing(["w2"])
    await backend.schedule("w2", url, 0.0)

    orig_publish = backend.publish_fetched
    fail_once = True

    async def flaky_publish(payload: dict[str, str]) -> str:
        nonlocal fail_once
        if fail_once:
            fail_once = False
            raise RuntimeError("simulated worker crash before publish_fetched")
        return await orig_publish(payload)

    backend.publish_fetched = flaky_publish  # type: ignore[method-assign]
    transport = httpx.ASGITransport(app=farm)
    async with httpx.AsyncClient(transport=transport) as client:
        w2 = CrawlWorker(
            worker_id="w2",
            ring=ring_1,
            backend=backend,
            raw_store=raw_store,
            politeness=politeness,
            client=client,
            allowed_domains={"statute-hub-04.example.test"},
        )
        with pytest.raises(RuntimeError, match="simulated worker crash"):
            await w2.run_until_empty(max_steps=5)

        assert raw_store.exists(url)
        assert await backend.stream_length() == 0
        assert await backend.inflight_length("w2") == 1

        ring_surv = ConsistentHashRing(["w0"])
        await backend.reclaim_dead_worker("w2", ring_surv, time.monotonic())
        w0 = CrawlWorker(
            worker_id="w0",
            ring=ring_surv,
            backend=backend,
            raw_store=raw_store,
            politeness=politeness,
            client=client,
            allowed_domains={"statute-hub-04.example.test"},
        )
        await w0.run_until_empty(max_steps=5)

    assert await backend.stream_length() == 1
    assert await backend.inflight_length("w0") == 0


@pytest.mark.asyncio
@pytest.mark.integration
async def test_redis_dead_worker_reclaim_integration(tmp_path: Path) -> None:
    """Live Docker Redis integration: reclaim_dead_worker moves inflight + queued URLs cleanly."""
    env_path = Path(__file__).resolve().parents[2] / ".env"
    redis_url = Settings(_env_file=env_path).redis_url if env_path.exists() else Settings().redis_url
    tag = uuid.uuid4().hex[:8]
    bloom_key = f"crawl:reclaim_bloom:{tag}"
    stream_key = f"crawl:reclaim_stream:{tag}"

    r_async = aioredis.from_url(redis_url)
    try:
        try:
            assert await r_async.ping() is True
        except Exception as exc:
            pytest.skip(f"Docker Redis unavailable: {exc}")

        backend = RedisCrawlBackend(r_async, stream_key=stream_key, bloom_key=bloom_key)
        farm = create_mock_farm(default_crawl_delay=0.01, slow_delay=0.01, rate_limit_failures=0)
        raw_store = RawPageStore(tmp_path / "raw")
        politeness = PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.01)

        urls = [
            "http://statute-hub-04.example.test/act-details-1.html",
            "http://statute-hub-05.example.test/act-details-1.html",
            "http://statute-hub-06.example.test/act-details-1.html",
        ]
        for u in urls:
            await backend.schedule(f"{tag}:w2", u, 0.0)

        inflight = await backend.pop_ready(f"{tag}:w2", time.monotonic())
        assert inflight is not None
        # Negative control: before reclaim, w2 has 1 in-flight + 2 queued
        assert await backend.inflight_length(f"{tag}:w2") == 1
        assert await backend.queue_length(f"{tag}:w2") == 2

        ring_2 = ConsistentHashRing([f"{tag}:w0", f"{tag}:w1"])
        reclaimed = await backend.reclaim_dead_worker(f"{tag}:w2", ring_2, time.monotonic())
        assert reclaimed == 3
        assert await backend.inflight_length(f"{tag}:w2") == 0
        assert await backend.queue_length(f"{tag}:w2") == 0

        transport = httpx.ASGITransport(app=farm)
        async with httpx.AsyncClient(transport=transport) as client:
            workers_2 = [
                CrawlWorker(
                    worker_id=wid,
                    ring=ring_2,
                    backend=backend,
                    raw_store=raw_store,
                    politeness=politeness,
                    client=client,
                    allowed_domains={
                        "statute-hub-04.example.test",
                        "statute-hub-05.example.test",
                        "statute-hub-06.example.test",
                    },
                )
                for wid in (f"{tag}:w0", f"{tag}:w1")
            ]
            await asyncio.gather(*(w.run_until_empty(max_steps=20) for w in workers_2))

        assert await backend.stream_length() == 3
        assert await backend.inflight_length(f"{tag}:w0") == 0
        assert await backend.inflight_length(f"{tag}:w1") == 0
    finally:
        try:
            await r_async.delete(
                bloom_key,
                f"{bloom_key}:set",
                stream_key,
                f"crawl:frontier:{tag}:w0",
                f"crawl:frontier:{tag}:w1",
                f"crawl:frontier:{tag}:w2",
                f"crawl:inflight:{tag}:w0",
                f"crawl:inflight:{tag}:w1",
                f"crawl:inflight:{tag}:w2",
            )
        except Exception:
            pass
        await r_async.aclose()


@pytest.mark.asyncio
async def test_worker_heartbeat_auto_reclaim_with_negative_control(tmp_path: Path) -> None:
    """Workers detect dead peers via heartbeat TTL, refresh ring, and reclaim inflight + queued."""
    farm = create_mock_farm(default_crawl_delay=0.01, slow_delay=0.01, rate_limit_failures=0)
    backend = InMemoryCrawlBackend()
    raw_store = RawPageStore(tmp_path / "raw")
    politeness = PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.01)

    now = time.monotonic()
    await backend.heartbeat("w0", now, ttl_seconds=5.0)
    await backend.heartbeat("w1", now, ttl_seconds=5.0)
    await backend.heartbeat("w2", now, ttl_seconds=0.05)

    urls = [
        "http://statute-hub-04.example.test/act-details-1.html",
        "http://statute-hub-05.example.test/act-details-1.html",
    ]
    for u in urls:
        await backend.schedule("w2", u, 0.0)
    inflight_u = await backend.pop_ready("w2", now)
    assert inflight_u is not None

    # Expire w2 heartbeat
    await asyncio.sleep(0.08)

    transport = httpx.ASGITransport(app=farm)
    async with httpx.AsyncClient(transport=transport) as client:
        # Negative control: auto_reclaim=False leaves w2 items stranded (> 0)
        w0_no_reclaim = CrawlWorker(
            worker_id="w0",
            ring=ConsistentHashRing(["w0", "w1", "w2"]),
            backend=backend,
            raw_store=raw_store,
            politeness=politeness,
            client=client,
            allowed_domains={"statute-hub-04.example.test", "statute-hub-05.example.test"},
            heartbeat_ttl_seconds=5.0,
            auto_reclaim=False,
        )
        await w0_no_reclaim.sync_membership_and_reclaim()
        assert await backend.inflight_length("w2") + await backend.queue_length("w2") > 0

        # Enabled: auto_reclaim=True detects dead w2, refreshes ring, and reclaims both
        workers_2 = [
            CrawlWorker(
                worker_id=wid,
                ring=ConsistentHashRing(["w0", "w1", "w2"]),
                backend=backend,
                raw_store=raw_store,
                politeness=politeness,
                client=client,
                allowed_domains={"statute-hub-04.example.test", "statute-hub-05.example.test"},
                heartbeat_ttl_seconds=5.0,
                auto_reclaim=True,
            )
            for wid in ("w0", "w1")
        ]
        await asyncio.gather(*(w.run_until_empty(max_steps=20) for w in workers_2))

    assert await backend.inflight_length("w2") == 0
    assert await backend.queue_length("w2") == 0
    assert sum(w.metrics.reclaimed_inflight for w in workers_2) == 1
    assert sum(w.metrics.reclaimed_frontier for w in workers_2) == 1
    assert await backend.stream_length() == 2


@pytest.mark.asyncio
async def test_at_least_once_crash_between_publish_and_mark_seen_dedupes_on_url_and_hash(
    tmp_path: Path,
) -> None:
    """Crash between publish_fetched and mark_seen emits duplicate stream event; index dedupes."""
    from legal.index.dedup import StreamDedupeIndex

    farm = create_mock_farm(default_crawl_delay=0.01, slow_delay=0.01, rate_limit_failures=0)
    backend = InMemoryCrawlBackend()
    raw_store = RawPageStore(tmp_path / "raw")
    politeness = PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.01)
    url = "http://statute-hub-04.example.test/act-details-1.html"
    await backend.schedule("w2", url, 0.0)

    now = time.monotonic()
    await backend.heartbeat("w0", now, ttl_seconds=5.0)
    await backend.heartbeat("w2", now, ttl_seconds=0.05)

    orig_mark_seen = backend.mark_seen
    fail_once = True

    async def crash_before_mark_seen(target_url: str) -> bool:
        nonlocal fail_once
        if fail_once:
            fail_once = False
            raise RuntimeError("simulated crash after publish_fetched before mark_seen")
        return await orig_mark_seen(target_url)

    backend.mark_seen = crash_before_mark_seen  # type: ignore[method-assign]
    transport = httpx.ASGITransport(app=farm)
    async with httpx.AsyncClient(transport=transport) as client:
        w2 = CrawlWorker(
            worker_id="w2",
            ring=ConsistentHashRing(["w2"]),
            backend=backend,
            raw_store=raw_store,
            politeness=politeness,
            client=client,
            allowed_domains={"statute-hub-04.example.test"},
        )
        with pytest.raises(RuntimeError, match="simulated crash after publish_fetched"):
            await w2.run_until_empty(max_steps=5)

        await asyncio.sleep(0.08)
        w0 = CrawlWorker(
            worker_id="w0",
            ring=ConsistentHashRing(["w0", "w2"]),
            backend=backend,
            raw_store=raw_store,
            politeness=politeness,
            client=client,
            allowed_domains={"statute-hub-04.example.test"},
            heartbeat_ttl_seconds=5.0,
            auto_reclaim=True,
        )
        await w0.run_until_empty(max_steps=10)

    assert await backend.stream_length() == 2
    idx = StreamDedupeIndex()
    for _, event_payload in backend._stream:
        idx.ingest_event(event_payload)
    assert len(idx.documents) == 1
    assert idx.duplicate_events_skipped == 1


def test_production_heartbeat_ttl_exceeds_delay_plus_timeout() -> None:
    cfg = Settings(_env_file=None)
    assert cfg.crawl_delay_seconds >= 2.2
    assert cfg.crawl_heartbeat_ttl_seconds > (
        cfg.crawl_delay_seconds + cfg.crawl_request_timeout_seconds
    )
