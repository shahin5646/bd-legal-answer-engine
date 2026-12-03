"""Tests for W4 next_fetch_at scheduled re-crawl, selective re-indexing, and cache invalidation."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import psycopg
import pytest

from legal.answer.cache import ExactQueryCache
from legal.core.config import Settings
from legal.crawl.politeness import PolitenessManager
from legal.crawl.recrawl import run_due_recrawls
from legal.crawl.store import RawPageStore
from mockweb.app import create_mock_farm


class _InMemoryAsyncRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def set(self, key: str, val: str, ex: int | None = None) -> None:
        self.store[key] = val

    async def sadd(self, key: str, *values: str) -> int:
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.update(values)
        return len(bucket) - before

    async def smembers(self, key: str) -> set[str]:
        return set(self.sets.get(key, set()))

    async def expire(self, key: str, seconds: int) -> bool:
        return True

    async def delete(self, *keys: str) -> int:
        removed = 0
        for k in keys:
            if k in self.store:
                del self.store[k]
                removed += 1
            if k in self.sets:
                del self.sets[k]
                removed += 1
        return removed


def _pg_url_or_skip() -> str:
    env_path = Path(__file__).resolve().parents[2] / ".env"
    cfg = Settings(_env_file=env_path) if env_path.exists() else Settings()
    try:
        with psycopg.connect(cfg.database_url, connect_timeout=2):
            pass
    except Exception as exc:
        pytest.skip(f"Docker Postgres unavailable: {exc}")
    return cfg.database_url


def _seed_page_and_act(
    db_url: str,
    *,
    url: str,
    domain: str,
    content_hash: str,
    next_fetch_at: datetime,
    chunk_id: str,
) -> int:
    now = datetime.now(UTC)
    with psycopg.connect(db_url) as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO crawl_pages (url, domain, status_code, content_hash, fetched_at, next_fetch_at, fail_count)
            VALUES (%s, %s, 200, %s, %s, %s, 0)
            """,
            (url, domain, content_hash, now - timedelta(days=8), next_fetch_at),
        )
        cur.execute(
            """
            INSERT INTO acts (source_url, title, language, status, crawled_at)
            VALUES (%s, %s, 'en', 'no_repeal_notice_found', %s)
            RETURNING id
            """,
            (url, "Synthetic Act v1", now - timedelta(days=8)),
        )
        act_id = cur.fetchone()[0]
        cur.execute(
            """
            INSERT INTO sections (act_id, number, heading, body, position)
            VALUES (%s, '1', 'Short title', 'v1 body', 1)
            RETURNING id
            """,
            (act_id,),
        )
        sec_id = cur.fetchone()[0]
        cur.execute(
            """
            INSERT INTO chunks (id, section_id, act_id, part_index, text, index_version)
            VALUES (%s, %s, %s, 0, 'Synthetic Act v1 | Sec 1\nv1 body', 'idx_v1')
            """,
            (chunk_id, sec_id, act_id),
        )
        conn.commit()
    return act_id


def _cleanup_urls(db_url: str, urls: list[str]) -> None:
    with psycopg.connect(db_url) as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM acts WHERE source_url = ANY(%s)", (urls,))
        act_ids = [r[0] for r in cur.fetchall()]
        if act_ids:
            cur.execute("DELETE FROM chunks WHERE act_id = ANY(%s)", (act_ids,))
            cur.execute("DELETE FROM sections WHERE act_id = ANY(%s)", (act_ids,))
            cur.execute("DELETE FROM acts WHERE id = ANY(%s)", (act_ids,))
        cur.execute("DELETE FROM crawl_pages WHERE url = ANY(%s)", (urls,))
        conn.commit()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_recrawl_unchanged_page_not_reindexed_and_cache_kept(
    tmp_path: Path, isolated_test_db: str
) -> None:
    db_url = isolated_test_db
    tag = uuid.uuid4().hex[:8]
    domain = f"recrawl-{tag}.example.test"
    url = f"http://{domain}/act-details-1.html"
    chunk_id = f"rc_{tag}_c1"
    farm = create_mock_farm(default_crawl_delay=0.01)
    transport = httpx.ASGITransport(app=farm)

    try:
        async with httpx.AsyncClient(transport=transport) as client:
            initial_resp = await client.get(url)
            initial_hash = hashlib.sha256(initial_resp.content).hexdigest()
            _seed_page_and_act(
                db_url,
                url=url,
                domain=domain,
                content_hash=initial_hash,
                next_fetch_at=datetime.now(UTC) - timedelta(minutes=5),
                chunk_id=chunk_id,
            )

            cache = ExactQueryCache(_InMemoryAsyncRedis(), index_version="idx_v1", answer_path_version="ap_v1")  # type: ignore[arg-type]
            await cache.set(
                f"q_{tag}",
                {"mode": "answered", "question_norm": f"q_{tag}", "sentences": []},
                chunk_ids=[chunk_id],
            )

            report = await run_due_recrawls(
                database_url=db_url,
                http_client=client,
                politeness=PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.01),
                raw_store=RawPageStore(tmp_path / "raw"),
                cache=cache,
                allowed_domains={domain},
            )
            assert report.unchanged == 1
            assert report.changed == 0
            assert report.reindexed_chunks == 0
            assert report.invalidated_cache_keys == 0
            assert await cache.get(f"q_{tag}") is not None

            # Negative control: with mismatched old hash, page IS treated as changed & invalidated
            with psycopg.connect(db_url) as conn, conn.cursor() as cur:
                cur.execute(
                    "UPDATE crawl_pages SET content_hash = 'stale', next_fetch_at = %s WHERE url = %s",
                    (datetime.now(UTC) - timedelta(minutes=1), url),
                )
                conn.commit()
            nc_report = await run_due_recrawls(
                database_url=db_url,
                http_client=client,
                politeness=PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.01),
                raw_store=RawPageStore(tmp_path / "raw2"),
                cache=cache,
                allowed_domains={domain},
            )
            assert nc_report.changed == 1
            assert nc_report.invalidated_cache_keys == 1
            assert await cache.get(f"q_{tag}") is None
    finally:
        _cleanup_urls(db_url, [url])


@pytest.mark.integration
@pytest.mark.asyncio
async def test_recrawl_changed_page_reindexes_and_invalidates_cache(
    tmp_path: Path, isolated_test_db: str
) -> None:
    db_url = isolated_test_db
    tag = uuid.uuid4().hex[:8]
    domain = f"recrawl-{tag}.example.test"
    url = f"http://{domain}/act-details-1.html"
    chunk_id = f"rc_{tag}_old"
    farm = create_mock_farm(default_crawl_delay=0.01)
    transport = httpx.ASGITransport(app=farm)

    try:
        async with httpx.AsyncClient(transport=transport) as client:
            v1_resp = await client.get(url)
            v1_hash = hashlib.sha256(v1_resp.content).hexdigest()
            act_id = _seed_page_and_act(
                db_url,
                url=url,
                domain=domain,
                content_hash=v1_hash,
                next_fetch_at=datetime.now(UTC) - timedelta(minutes=5),
                chunk_id=chunk_id,
            )

            cache = ExactQueryCache(_InMemoryAsyncRedis(), index_version="idx_v1", answer_path_version="ap_v1")  # type: ignore[arg-type]
            await cache.set(
                f"q_changed_{tag}",
                {"mode": "answered", "question_norm": f"q_changed_{tag}", "sentences": []},
                chunk_ids=[chunk_id],
            )

            # Negative control: without cache invalidation (cache=None), cached answer stays stale
            farm.state.farm.page_versions[(domain, "/act-details-1.html")] = 2
            await run_due_recrawls(
                database_url=db_url,
                http_client=client,
                politeness=PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.01),
                raw_store=RawPageStore(tmp_path / "raw_nc"),
                cache=None,
                allowed_domains={domain},
            )
            assert await cache.get(f"q_changed_{tag}") is not None

            # Now bump to v3 and run with cache enabled -> re-indexed & cache invalidated
            farm.state.farm.page_versions[(domain, "/act-details-1.html")] = 3
            with psycopg.connect(db_url) as conn, conn.cursor() as cur:
                cur.execute(
                    "UPDATE crawl_pages SET next_fetch_at = %s WHERE url = %s",
                    (datetime.now(UTC) - timedelta(minutes=1), url),
                )
                cur.execute("SELECT id FROM chunks WHERE act_id = %s", (act_id,))
                v2_chunk_ids = [r[0] for r in cur.fetchall()]
                conn.commit()
            await cache.set(
                f"q_changed_{tag}",
                {"mode": "answered", "question_norm": f"q_changed_{tag}", "sentences": []},
                chunk_ids=v2_chunk_ids,
            )

            report = await run_due_recrawls(
                database_url=db_url,
                http_client=client,
                politeness=PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.01),
                raw_store=RawPageStore(tmp_path / "raw"),
                cache=cache,
                allowed_domains={domain},
            )
            assert report.changed == 1
            assert report.reindexed_chunks >= 1
            assert report.invalidated_cache_keys == 1
            assert await cache.get(f"q_changed_{tag}") is None

            with psycopg.connect(db_url) as conn, conn.cursor() as cur:
                cur.execute("SELECT id, text FROM chunks WHERE act_id = %s", (act_id,))
                new_rows = cur.fetchall()
            assert len(new_rows) >= 1
            assert all(r[0] != chunk_id for r in new_rows)
            assert "(v3)" in new_rows[0][1]
    finally:
        _cleanup_urls(db_url, [url])


@pytest.mark.integration
@pytest.mark.asyncio
async def test_recrawl_changed_page_does_not_invalidate_other_page_cache(
    tmp_path: Path, isolated_test_db: str
) -> None:
    db_url = isolated_test_db
    tag = uuid.uuid4().hex[:8]
    domain = f"recrawl-{tag}.example.test"
    url1 = f"http://{domain}/act-details-1.html"
    url2 = f"http://{domain}/act-details-2.html"
    c1 = f"rc_{tag}_1"
    c2 = f"rc_{tag}_2"
    farm = create_mock_farm(default_crawl_delay=0.01)
    transport = httpx.ASGITransport(app=farm)

    try:
        async with httpx.AsyncClient(transport=transport) as client:
            h1 = hashlib.sha256((await client.get(url1)).content).hexdigest()
            h2 = hashlib.sha256((await client.get(url2)).content).hexdigest()
            _seed_page_and_act(
                db_url,
                url=url1,
                domain=domain,
                content_hash=h1,
                next_fetch_at=datetime.now(UTC) - timedelta(minutes=5),
                chunk_id=c1,
            )
            _seed_page_and_act(
                db_url,
                url=url2,
                domain=domain,
                content_hash=h2,
                next_fetch_at=datetime.now(UTC) + timedelta(days=5),
                chunk_id=c2,
            )

            cache = ExactQueryCache(_InMemoryAsyncRedis(), index_version="idx_v1", answer_path_version="ap_v1")  # type: ignore[arg-type]
            await cache.set(f"q1_{tag}", {"mode": "answered", "question_norm": f"q1_{tag}", "sentences": []}, chunk_ids=[c1])
            await cache.set(f"q2_{tag}", {"mode": "answered", "question_norm": f"q2_{tag}", "sentences": []}, chunk_ids=[c2])

            farm.state.farm.page_versions[(domain, "/act-details-1.html")] = 2
            report = await run_due_recrawls(
                database_url=db_url,
                http_client=client,
                politeness=PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.01),
                raw_store=RawPageStore(tmp_path / "raw"),
                cache=cache,
                allowed_domains={domain},
            )
            assert report.changed == 1
            assert await cache.get(f"q1_{tag}") is None
            assert await cache.get(f"q2_{tag}") is not None
    finally:
        _cleanup_urls(db_url, [url1, url2])


@pytest.mark.integration
@pytest.mark.asyncio
async def test_recrawl_kill_switch_prevents_scheduled_fetches(
    tmp_path: Path, isolated_test_db: str
) -> None:
    db_url = isolated_test_db
    tag = uuid.uuid4().hex[:8]
    domain = f"recrawl-{tag}.example.test"
    url = f"http://{domain}/act-details-1.html"
    farm = create_mock_farm(default_crawl_delay=0.01)
    transport = httpx.ASGITransport(app=farm)

    try:
        _seed_page_and_act(
            db_url,
            url=url,
            domain=domain,
            content_hash="old_hash",
            next_fetch_at=datetime.now(UTC) - timedelta(minutes=5),
            chunk_id=f"rc_{tag}_ks",
        )
        async with httpx.AsyncClient(transport=transport) as client:
            killed_report = await run_due_recrawls(
                database_url=db_url,
                http_client=client,
                politeness=PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.01),
                raw_store=RawPageStore(tmp_path / "raw"),
                kill_switch=True,
                allowed_domains={domain},
            )
            assert killed_report.stopped_reason == "kill_switch"
            assert killed_report.fetched == 0
            assert len(farm.state.farm.request_times[domain]) == 0

            # Negative control: with kill_switch=False, due page IS fetched
            active_report = await run_due_recrawls(
                database_url=db_url,
                http_client=client,
                politeness=PolitenessManager(user_agent="BDLegalEngineBot/0.1", default_delay=0.01),
                raw_store=RawPageStore(tmp_path / "raw"),
                kill_switch=False,
                allowed_domains={domain},
            )
            assert active_report.fetched == 1
    finally:
        _cleanup_urls(db_url, [url])
