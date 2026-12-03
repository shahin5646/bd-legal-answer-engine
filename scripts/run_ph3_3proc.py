"""Run 3 separate OS worker processes on 1 machine against Docker Redis and the mock farm (P-H3)."""

from __future__ import annotations

import argparse
import asyncio
import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import redis.asyncio as aioredis
import uvicorn

from legal.core.config import Settings
from legal.crawl.hash_ring import ConsistentHashRing
from legal.crawl.store import RedisCrawlBackend
from legal.index.dedup import StreamDedupeIndex
from mockweb.app import MOCK_DOMAINS, create_mock_farm

_ROOT = Path(__file__).resolve().parents[1]

WORKER_SCRIPT = """
import asyncio
import json
import sys
import time
from pathlib import Path

import httpx
import redis.asyncio as aioredis

ROOT = Path(__ROOT__)
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from legal.crawl.hash_ring import ConsistentHashRing
from legal.crawl.politeness import PolitenessManager
from legal.crawl.store import RawPageStore, RedisCrawlBackend
from legal.crawl.worker import CrawlWorker
from mockweb.app import MOCK_DOMAINS


class _MockTransport(httpx.AsyncHTTPTransport):
    def __init__(self, target_port: int) -> None:
        super().__init__()
        self._target_port = target_port

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        orig_host = request.url.host
        request.headers["host"] = orig_host
        request.url = request.url.copy_with(scheme="http", host="127.0.0.1", port=self._target_port)
        return await super().handle_async_request(request)


async def main() -> None:
    wid = sys.argv[1]
    redis_url = sys.argv[2]
    stream_key = sys.argv[3]
    bloom_key = sys.argv[4]
    raw_dir = Path(sys.argv[5])
    target_port = int(sys.argv[6])
    stop_flag = Path(sys.argv[7])
    log_path = Path(sys.argv[8])
    metrics_path = Path(sys.argv[9])

    r_async = aioredis.from_url(redis_url)
    backend = RedisCrawlBackend(r_async, stream_key=stream_key, bloom_key=bloom_key)
    raw_store = RawPageStore(raw_dir)
    politeness = PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.05)
    ring = ConsistentHashRing(["w0", "w1", "w2"])

    async with httpx.AsyncClient(transport=_MockTransport(target_port), timeout=5.0) as client:
        worker = CrawlWorker(
            worker_id=wid,
            ring=ring,
            backend=backend,
            raw_store=raw_store,
            politeness=politeness,
            client=client,
            allowed_domains=set(MOCK_DOMAINS),
            heartbeat_ttl_seconds=0.8,
            auto_reclaim=True,
        )
        while True:
            processed = await worker.run_until_empty(max_steps=1)
            if processed:
                with log_path.open("a", encoding="utf-8") as f:
                    f.write(
                        json.dumps({"worker": wid, "decisions": processed, "ts": time.time()})
                        + "\\n"
                    )
            if (
                stop_flag.exists()
                and await backend.queue_length(wid) == 0
                and await backend.inflight_length(wid) == 0
                and not await backend.dead_workers(time.monotonic())
            ):
                break
            await asyncio.sleep(0.02)
    metrics_path.write_text(
        json.dumps(
            {
                "pages_fetched": worker.metrics.pages_fetched,
                "not_modified_304": worker.metrics.not_modified_304,
                "robots_skips": worker.metrics.robots_skips,
                "seen_skips": worker.metrics.seen_skips,
                "backoffs": worker.metrics.backoffs,
                "politeness_violations": worker.metrics.politeness_violations,
                "reclaimed_inflight": worker.metrics.reclaimed_inflight,
                "reclaimed_frontier": worker.metrics.reclaimed_frontier,
                "errors": dict(worker.metrics.errors_by_class),
            }
        ),
        encoding="utf-8",
    )
    await r_async.aclose()


asyncio.run(main())
""".replace("__ROOT__", repr(str(_ROOT)))


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def main(kill_delay: float) -> None:
    redis_url = Settings(_env_file=_ROOT / ".env").redis_url
    tag = uuid.uuid4().hex[:8]
    bloom_key = f"crawl:ph3_bloom:{tag}"
    stream_key = f"crawl:ph3_stream:{tag}"

    farm = create_mock_farm(default_crawl_delay=0.05, slow_delay=0.05, rate_limit_failures=0)
    port = _free_port()
    config = uvicorn.Config(farm, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        await asyncio.sleep(0.05)

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        raw_dir = tmp / "raw"
        stop_flag = tmp / "stop.flag"
        worker_py = tmp / "worker_proc.py"
        worker_py.write_text(WORKER_SCRIPT, encoding="utf-8")

        r_async = aioredis.from_url(redis_url)
        stale = await r_async.keys("crawl:*")
        if stale:
            await r_async.delete(*stale)
        backend = RedisCrawlBackend(r_async, stream_key=stream_key, bloom_key=bloom_key)
        now = time.monotonic()
        for wid in ("w0", "w1", "w2"):
            await backend.heartbeat(wid, now, ttl_seconds=2.0)

        ring_3 = ConsistentHashRing(["w0", "w1", "w2"])
        all_urls = [
            f"http://{domain}/act-details-{i}.html"
            for domain in MOCK_DOMAINS
            for i in range(1, 5)
        ]
        for url in all_urls:
            await backend.schedule(ring_3.owner(url.split("/")[2]), url, 0.0)

        w2_initial_q = await backend.queue_length("w2")
        procs: dict[str, subprocess.Popen[str]] = {}
        logs = {wid: tmp / f"log_{wid}.jsonl" for wid in ("w0", "w1", "w2")}
        metrics_files = {wid: tmp / f"metrics_{wid}.json" for wid in ("w0", "w1", "w2")}
        for wid in ("w0", "w1", "w2"):
            procs[wid] = subprocess.Popen(
                [
                    sys.executable,
                    str(worker_py),
                    wid,
                    redis_url,
                    stream_key,
                    bloom_key,
                    str(raw_dir),
                    str(port),
                    str(stop_flag),
                    str(logs[wid]),
                    str(metrics_files[wid]),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

        # Wait until w2 has processed at least one URL, then wait kill_delay and kill w2.
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if logs["w2"].exists() and logs["w2"].read_text(encoding="utf-8").strip():
                break
            await asyncio.sleep(0.02)

        await asyncio.sleep(kill_delay)
        inflight_at_kill = await backend.inflight_length("w2")
        procs["w2"].kill()
        procs["w2"].wait(timeout=5)

        # Harness does NOT reclaim or update rings; surviving workers detect w2 heartbeat expiry.
        stop_flag.write_text("drain", encoding="utf-8")
        for wid in ("w0", "w1"):
            procs[wid].wait(timeout=60)
            assert procs[wid].returncode == 0, procs[wid].stderr.read()

        q0 = await backend.queue_length("w0")
        q1 = await backend.queue_length("w1")
        q2 = await backend.queue_length("w2")
        inf0 = await backend.inflight_length("w0")
        inf1 = await backend.inflight_length("w1")
        inf2 = await backend.inflight_length("w2")
        stream_entries = await r_async.xrange(stream_key, count=1000)
        stream_len = len(stream_entries)
        stream_payloads = [
            {
                (k.decode("utf-8") if isinstance(k, bytes) else k): (
                    v.decode("utf-8") if isinstance(v, bytes) else v
                )
                for k, v in fields.items()
            }
            for _, fields in stream_entries
        ]
        worker_metrics = {
            wid: json.loads(metrics_files[wid].read_text(encoding="utf-8"))
            for wid in ("w0", "w1")
            if metrics_files[wid].exists()
        }
        saved_pages = (
            len([p for p in raw_dir.rglob("*.html") if p.is_file()]) if raw_dir.exists() else 0
        )

        stale_end = await r_async.keys("crawl:*")
        if stale_end:
            await r_async.delete(*stale_end)
        await r_async.aclose()

    server.should_exit = True
    thread.join(timeout=5)

    fstate = farm.state.farm
    violations = 0
    for ts_list in fstate.request_times.values():
        ts_sorted = sorted(ts_list)
        for a, b in zip(ts_sorted[:-1], ts_sorted[1:], strict=True):
            if b - a < 0.045:
                violations += 1

    dedupe_idx = StreamDedupeIndex()
    for payload in stream_payloads:
        dedupe_idx.ingest_event(payload)

    stream_urls = [p["url"] for p in stream_payloads]
    duplicates = len(stream_urls) - len(set(stream_urls))
    max_in_flight = max(fstate.max_in_flight.values()) if fstate.max_in_flight else 0
    total_http = sum(len(v) for v in fstate.request_times.values())
    robots_skips = sum(m["robots_skips"] for m in worker_metrics.values())
    reclaimed_inflight = sum(m["reclaimed_inflight"] for m in worker_metrics.values())
    reclaimed_frontier = sum(m["reclaimed_frontier"] for m in worker_metrics.values())
    unique_stream = len(set(stream_urls))
    aborted_requests = total_http - len(stream_urls)

    assert q0 == 0 and q1 == 0 and q2 == 0
    assert inf0 == 0 and inf1 == 0 and inf2 == 0
    assert unique_stream + robots_skips == len(all_urls)
    assert saved_pages == unique_stream
    assert len(dedupe_idx.documents) == unique_stream
    assert duplicates == 0
    assert aborted_requests >= 0
    assert violations == 0
    assert max_in_flight == 1

    summary = {
        "mode": "3 OS processes, 1 machine, mock farm",
        "kill_delay_s": kill_delay,
        "machines": 1,
        "workers_started": 3,
        "worker_killed": "w2",
        "pids": {k: p.pid for k, p in procs.items()},
        "domains": len(MOCK_DOMAINS),
        "urls_seeded": len(all_urls),
        "w2_initial_queue": w2_initial_q,
        "inflight_at_kill": inflight_at_kill,
        "reclaimed_inflight": reclaimed_inflight,
        "reclaimed_frontier": reclaimed_frontier,
        "final_queues": {"w0": q0, "w1": q1, "w2": q2},
        "final_inflight": {"w0": inf0, "w1": inf1, "w2": inf2},
        "total_http_requests": total_http,
        "aborted_requests": aborted_requests,
        "saved_files": saved_pages,
        "unique_stream_urls": unique_stream,
        "unique_indexed_docs": len(dedupe_idx.documents),
        "robots_skips": robots_skips,
        "duplicate_fetches": duplicates,
        "max_in_flight_per_domain": max_in_flight,
        "politeness_violations": violations,
        "redis_stream_events": stream_len,
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--kill-delay", type=float, default=0.25)
    args = parser.parse_args()
    asyncio.run(main(args.kill_delay))
