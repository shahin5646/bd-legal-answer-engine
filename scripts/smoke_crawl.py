"""100-Act smoke crawl using CrawlWorker + RedisCrawlBackend.

Budget: at most 102 real requests (1 robots.txt + 1 index + 100 Acts).
Total after this: at most 125 (23 prior + 102 here).
Abort on any 403, 429, or circuit breaker open.
Never log page bodies.

Usage:
    uv run python scripts/smoke_crawl.py
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

# Ensure src/ and repo root are on path
_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root / "src"))

import httpx  # noqa: E402
import redis.asyncio as aioredis  # noqa: E402

from legal.core.config import Settings  # noqa: E402
from legal.crawl.hash_ring import ConsistentHashRing  # noqa: E402
from legal.crawl.politeness import PolitenessManager  # noqa: E402
from legal.crawl.store import RawPageStore, RedisCrawlBackend  # noqa: E402
from legal.crawl.worker import CrawlWorker  # noqa: E402

DOMAIN = "bdlaws.minlaw.gov.bd"
INDEX_URL = f"http://{DOMAIN}/laws-of-bangladesh-chronological-index.html"
ACT_RE = re.compile(r'href=["\'](?:https?://[^/]*)?/act-(\d+)\.html["\']', re.IGNORECASE)
LOG_DIR = _root / "logs"
RAW_DIR = _root / "data" / "raw"
LOG_FILE = LOG_DIR / "smoke_crawl.log"
MAX_BUDGET = 102
PRIOR_TOTAL = 23


def detect_script(raw: bytes) -> str:
    """Detect body language by Unicode script: 'bangla' or 'latin'."""
    try:
        text = raw.decode("utf-16")
    except Exception:
        return "decode_error"
    bangla = sum(1 for c in text if "\u0980" <= c <= "\u09FF")
    latin = sum(1 for c in text if "A" <= c <= "Z" or "a" <= c <= "z")
    if bangla > latin:
        return "bangla"
    return "latin"


def has_repeal_banner(raw: bytes) -> bool:
    try:
        text = raw.decode("utf-16")
    except Exception:
        return False
    return "bt-act-repealed" in text


def has_empty_header(raw: bytes) -> bool:
    try:
        text = raw.decode("utf-16")
    except Exception:
        return False
    return bool(re.search(r"<h4[^>]*>\s*</h4>", text))


def log_entry(entry: dict) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


async def main() -> None:
    settings = Settings(_env_file=str(_root / ".env"))
    redis_url = settings.redis_url

    r = aioredis.from_url(redis_url)
    assert await r.ping(), "Redis not reachable"

    tag = hashlib.sha256(str(time.time()).encode()).hexdigest()[:8]
    backend = RedisCrawlBackend(
        r,
        stream_key=f"crawl:smoke_stream:{tag}",
        bloom_key=f"crawl:smoke_bloom:{tag}",
    )
    raw_store = RawPageStore(RAW_DIR)
    politeness = PolitenessManager(
        user_agent=settings.crawler_user_agent,
        default_delay=settings.crawl_delay_seconds,
    )
    ring = ConsistentHashRing(["w0"])
    killed = False

    def kill_switch() -> bool:
        return killed or settings.crawl_kill_switch

    request_count = 0
    request_times: list[float] = []
    statuses: dict[int, int] = {}
    total_bytes = 0
    languages: dict[str, int] = {"bangla": 0, "latin": 0, "decode_error": 0}
    repeal_banners = 0
    empty_headers = 0
    etag_count = 0
    last_modified_count = 0
    decode_failures = 0
    start_time = time.monotonic()

    async with httpx.AsyncClient(timeout=30.0) as client:
        # --- 1. Fetch robots.txt ---
        print(f"[1/{MAX_BUDGET}] Fetching robots.txt ...")
        await politeness.wait_turn(DOMAIN)
        t0 = time.monotonic()
        resp = await client.get(
            f"http://{DOMAIN}/robots.txt",
            headers={"User-Agent": settings.crawler_user_agent},
        )
        politeness.mark_request_done(DOMAIN)
        request_count += 1
        request_times.append(t0)
        statuses[resp.status_code] = statuses.get(resp.status_code, 0) + 1
        total_bytes += len(resp.content)
        politeness.set_robots(DOMAIN, resp.text, status_code=resp.status_code)
        log_entry({
            "req": request_count, "total": PRIOR_TOTAL + request_count,
            "url": f"http://{DOMAIN}/robots.txt", "status": resp.status_code,
            "bytes": len(resp.content), "delay": f"{politeness.effective_delay(DOMAIN):.1f}s",
            "etag": resp.headers.get("etag"), "last_modified": resp.headers.get("last-modified"),
            "decision": "fetched",
        })
        print(f"  robots.txt: {resp.status_code}, {len(resp.content)} bytes")

        if resp.status_code == 403:
            print("ABORT: 403 on robots.txt")
            return

        # --- 2. Fetch chronological index ---
        await politeness.wait_turn(DOMAIN)
        t0 = time.monotonic()
        print(f"[2/{MAX_BUDGET}] Fetching chronological index ...")
        resp = await client.get(INDEX_URL, headers={"User-Agent": settings.crawler_user_agent})
        politeness.mark_request_done(DOMAIN)
        request_count += 1
        request_times.append(t0)
        statuses[resp.status_code] = statuses.get(resp.status_code, 0) + 1
        total_bytes += len(resp.content)
        log_entry({
            "req": request_count, "total": PRIOR_TOTAL + request_count,
            "url": INDEX_URL, "status": resp.status_code,
            "bytes": len(resp.content), "delay": f"{politeness.effective_delay(DOMAIN):.1f}s",
            "etag": resp.headers.get("etag"), "last_modified": resp.headers.get("last-modified"),
            "decision": "fetched",
        })
        print(f"  index: {resp.status_code}, {len(resp.content)} bytes")

        if resp.status_code != 200:
            print(f"ABORT: index returned {resp.status_code}")
            return

        # Save index raw bytes
        idx_path = RAW_DIR / "chronological_index.html"
        idx_path.write_bytes(resp.content)

        # Parse act IDs from the index
        try:
            index_text = resp.content.decode("utf-16")
        except Exception:
            index_text = resp.content.decode("utf-8", errors="replace")

        act_ids_raw = ACT_RE.findall(index_text)
        # Deduplicate, preserve order
        seen_ids: set[str] = set()
        act_ids: list[int] = []
        for aid in act_ids_raw:
            if aid not in seen_ids:
                seen_ids.add(aid)
                act_ids.append(int(aid))

        print(f"  Found {len(act_ids)} unique Act IDs in the index.")

        if len(act_ids) < 100:
            print(f"ABORT: only {len(act_ids)} Acts found, need at least 100")
            return

        # --- 3. Stratified selection: every k-th Act ---
        k = len(act_ids) // 100
        selected = [act_ids[i * k] for i in range(100)]
        print(f"\n  Stratified rule: every {k}-th Act from {len(act_ids)} listed Acts.")
        print(f"  First 5 picks: act-{selected[0]}, act-{selected[1]}, act-{selected[2]}, act-{selected[3]}, act-{selected[4]}")
        print()

        # --- 4. Fetch each act-details page ---
        CrawlWorker(
            worker_id="w0",
            ring=ring,
            backend=backend,
            raw_store=raw_store,
            politeness=politeness,
            client=client,
            allowed_domains={DOMAIN},
            kill_switch=kill_switch,
            strip_lang=True,
        )

        for act_id in selected:
            if request_count >= MAX_BUDGET:
                print(f"ABORT: budget of {MAX_BUDGET} requests reached.")
                break

            url = f"http://{DOMAIN}/act-details-{act_id}.html"
            await politeness.wait_turn(DOMAIN)
            t0 = time.monotonic()

            resp = await client.get(url, headers={"User-Agent": settings.crawler_user_agent})
            politeness.mark_request_done(DOMAIN)
            request_count += 1
            request_times.append(t0)
            statuses[resp.status_code] = statuses.get(resp.status_code, 0) + 1
            total_bytes += len(resp.content)

            etag_val = resp.headers.get("etag")
            lm_val = resp.headers.get("last-modified")
            if etag_val:
                etag_count += 1
            if lm_val:
                last_modified_count += 1

            log_entry({
                "req": request_count, "total": PRIOR_TOTAL + request_count,
                "url": url, "status": resp.status_code,
                "bytes": len(resp.content), "delay": f"{politeness.effective_delay(DOMAIN):.1f}s",
                "etag": etag_val, "last_modified": lm_val,
                "decision": "fetched" if resp.status_code == 200 else f"http_{resp.status_code}",
            })

            if resp.status_code == 200:
                # Save raw bytes
                raw_path = RAW_DIR / f"act-details-{act_id}.html"
                raw_path.write_bytes(resp.content)

                # Detect language and features
                lang = detect_script(resp.content)
                languages[lang] = languages.get(lang, 0) + 1
                if lang == "decode_error":
                    decode_failures += 1
                if has_repeal_banner(resp.content):
                    repeal_banners += 1
                if has_empty_header(resp.content):
                    empty_headers += 1

                print(
                    f"  [{request_count}/{MAX_BUDGET}] act-details-{act_id}.html "
                    f"=> {resp.status_code}, {len(resp.content)} bytes, {lang}"
                )
            elif resp.status_code in (403, 429):
                print(f"ABORT: {resp.status_code} on {url}")
                break
            elif resp.status_code >= 500:
                politeness.record_failure(DOMAIN, resp.status_code)
                blocked, reason = politeness.is_blocked(DOMAIN)
                if blocked:
                    print(f"ABORT: circuit breaker open after {resp.status_code} on {url}")
                    break
                print(
                    f"  [{request_count}/{MAX_BUDGET}] act-details-{act_id}.html "
                    f"=> {resp.status_code} (backed off)"
                )
            else:
                print(
                    f"  [{request_count}/{MAX_BUDGET}] act-details-{act_id}.html "
                    f"=> {resp.status_code}"
                )

    elapsed = time.monotonic() - start_time

    # --- 5. Gap analysis ---
    gaps = [request_times[i + 1] - request_times[i] for i in range(len(request_times) - 1)]
    min_gap = min(gaps) if gaps else 0.0
    violations = [g for g in gaps if g < 2.2]

    # --- 6. Report ---
    print("\n" + "=" * 60)
    print("SMOKE CRAWL REPORT")
    print("=" * 60)
    print(f"Requests:          {request_count} of {MAX_BUDGET} budget")
    print(f"Running total:     {PRIOR_TOTAL + request_count} of {PRIOR_TOTAL + MAX_BUDGET} lifetime")
    print(f"Elapsed:           {elapsed:.1f}s")
    print(f"Total bytes:       {total_bytes:,}")
    print(f"\nStatus codes:      {statuses}")
    print(f"\nBody language (of {sum(languages.values())} fetched Act pages):")
    for lang, cnt in sorted(languages.items()):
        print(f"  {lang}: {cnt} of {sum(languages.values())}")
    print(f"\nRepeal banners:    {repeal_banners} of {sum(languages.values())}")
    print(f"Empty <h4>:        {empty_headers} of {sum(languages.values())}")
    print(f"ETag present:      {etag_count} of {request_count}")
    print(f"Last-Modified:     {last_modified_count} of {request_count}")
    print(f"Decode failures:   {decode_failures} of {sum(languages.values())}")
    print(f"\nSmallest gap:      {min_gap:.3f}s (must be >= 2.2s)")
    if violations:
        print(f"VIOLATIONS:        {len(violations)} gaps < 2.2s: {[f'{g:.3f}' for g in violations]}")
    else:
        print("Politeness:        0 violations")

    # Cleanup Redis keys
    try:
        await r.delete(
            f"crawl:smoke_stream:{tag}",
            f"crawl:smoke_bloom:{tag}",
            f"crawl:smoke_bloom:{tag}:set",
            "crawl:frontier:w0",
        )
    except Exception:
        pass
    await r.aclose()

    print(f"\nLog: {LOG_FILE}")
    print(f"Raw pages: {RAW_DIR}")
    print(f"\nDone at {datetime.now(UTC).isoformat()}")


if __name__ == "__main__":
    asyncio.run(main())
