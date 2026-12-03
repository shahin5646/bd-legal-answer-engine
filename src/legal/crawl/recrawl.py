"""Scheduled re-crawl using content_hash, selective re-indexing, and cache invalidation (W4)."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
import psycopg

from legal.answer.cache import ExactQueryCache
from legal.crawl.politeness import PolitenessManager
from legal.crawl.store import RawPageStore
from legal.index.chunker import chunk_act_sections
from legal.index.dedup import simhash64
from legal.parse.bdlaws import ParsedAct, ParseError, parse_bdlaws_bytes, parse_bdlaws_html


@dataclass
class RecrawlReport:
    """Summary of one scheduled re-crawl pass."""

    due_checked: int = 0
    fetched: int = 0
    unchanged: int = 0
    changed: int = 0
    reindexed_chunks: int = 0
    invalidated_cache_keys: int = 0
    stopped_reason: str = "completed"


def _parse_raw_page(raw_bytes: bytes, url: str) -> ParsedAct | None:
    if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        res = parse_bdlaws_bytes(raw_bytes, source_url=url)
        return res if isinstance(res, ParsedAct) else None
    try:
        return parse_bdlaws_html(raw_bytes.decode("utf-8"), source_url=url)
    except (UnicodeDecodeError, ParseError):
        return None


async def run_due_recrawls(
    *,
    database_url: str,
    http_client: httpx.AsyncClient,
    politeness: PolitenessManager,
    raw_store: RawPageStore,
    cache: ExactQueryCache | None = None,
    kill_switch: Callable[[], bool] | bool = False,
    daily_cap: int | None = None,
    recrawl_interval: timedelta = timedelta(days=7),
    now: datetime | None = None,
    index_version: str = "idx_v1",
    allowed_domains: set[str] | None = None,
) -> RecrawlReport:
    """Fetch due crawl_pages, skip unchanged content_hash, re-index changed pages, invalidate cache."""
    report = RecrawlReport()
    current_time = now or datetime.now(UTC)

    def _is_killed() -> bool:
        return kill_switch() if callable(kill_switch) else bool(kill_switch)

    if _is_killed():
        report.stopped_reason = "kill_switch"
        return report

    with psycopg.connect(database_url, connect_timeout=3) as conn:
        with conn.cursor() as cur:
            if allowed_domains is not None:
                cur.execute(
                    """
                    SELECT url, domain, content_hash, fail_count
                    FROM crawl_pages
                    WHERE (next_fetch_at IS NULL OR next_fetch_at <= %s)
                      AND domain = ANY(%s)
                    ORDER BY next_fetch_at NULLS FIRST, url
                    """,
                    (current_time, sorted(allowed_domains)),
                )
            else:
                cur.execute(
                    """
                    SELECT url, domain, content_hash, fail_count
                    FROM crawl_pages
                    WHERE next_fetch_at IS NULL OR next_fetch_at <= %s
                    ORDER BY next_fetch_at NULLS FIRST, url
                    """,
                    (current_time,),
                )
            due_rows = cur.fetchall()

        for url, domain, old_hash, fail_count in due_rows:
            if _is_killed():
                report.stopped_reason = "kill_switch"
                break
            if daily_cap is not None and report.fetched >= daily_cap:
                report.stopped_reason = "daily_cap"
                break

            report.due_checked += 1
            if politeness.get_cached_robots(domain) is None:
                try:
                    robots_resp = await http_client.get(
                        f"http://{domain}/robots.txt",
                        headers={"User-Agent": politeness.user_agent},
                    )
                    politeness.set_robots(
                        domain,
                        robots_resp.text if robots_resp.status_code == 200 else "",
                        status_code=robots_resp.status_code,
                    )
                except httpx.HTTPError:
                    politeness.set_robots(domain, "", status_code=404)

            if not politeness.is_allowed(domain, url):
                continue
            blocked, _ = politeness.is_blocked(domain)
            if blocked:
                continue

            await politeness.wait_turn(domain)
            try:
                resp = await http_client.get(
                    url,
                    headers={"User-Agent": politeness.user_agent},
                    follow_redirects=True,
                )
            except httpx.HTTPError:
                politeness.mark_request_done(domain)
                politeness.record_failure(domain, 503)
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE crawl_pages SET fail_count = %s, next_fetch_at = %s WHERE url = %s",
                        (fail_count + 1, current_time + timedelta(minutes=15), url),
                    )
                conn.commit()
                continue

            report.fetched += 1
            politeness.mark_request_done(domain)
            if resp.status_code in (403, 429) or resp.status_code >= 500:
                politeness.record_failure(domain, resp.status_code)
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE crawl_pages SET status_code = %s, fail_count = %s, next_fetch_at = %s WHERE url = %s",
                        (
                            resp.status_code,
                            fail_count + 1,
                            current_time + timedelta(minutes=15),
                            url,
                        ),
                    )
                conn.commit()
                continue

            politeness.record_success(domain)
            raw_bytes = resp.content
            new_hash = hashlib.sha256(raw_bytes).hexdigest()
            next_due = current_time + recrawl_interval

            if old_hash is not None and new_hash == old_hash:
                report.unchanged += 1
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE crawl_pages
                        SET status_code = %s, fetched_at = %s, next_fetch_at = %s, fail_count = 0
                        WHERE url = %s
                        """,
                        (resp.status_code, current_time, next_due, url),
                    )
                conn.commit()
                continue

            report.changed += 1
            raw_path = raw_store.save(url, raw_bytes)
            parsed = _parse_raw_page(raw_bytes, url)
            simhash_val = (
                simhash64(" ".join(s.body for s in parsed.sections))
                if parsed is not None
                else None
            )

            old_chunk_ids: list[str] = []
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE crawl_pages
                    SET status_code = %s,
                        content_hash = %s,
                        simhash = %s,
                        fetched_at = %s,
                        next_fetch_at = %s,
                        fail_count = 0,
                        raw_path = %s
                    WHERE url = %s
                    """,
                    (
                        resp.status_code,
                        new_hash,
                        simhash_val,
                        current_time,
                        next_due,
                        str(raw_path),
                        url,
                    ),
                )

                if parsed is not None:
                    cur.execute("SELECT id FROM acts WHERE source_url = %s", (url,))
                    act_row = cur.fetchone()
                    if act_row is not None:
                        act_id = act_row[0]
                        cur.execute("SELECT id FROM chunks WHERE act_id = %s", (act_id,))
                        old_chunk_ids = [r[0] for r in cur.fetchall()]
                        cur.execute("DELETE FROM chunks WHERE act_id = %s", (act_id,))
                        cur.execute("DELETE FROM sections WHERE act_id = %s", (act_id,))
                        cur.execute(
                            """
                            UPDATE acts
                            SET title = %s, act_no = %s, year = %s, enacted_on = %s, kind = %s,
                                language = %s, status = %s, status_evidence = %s,
                                repealed_by = %s, repealed_by_kind = %s, crawled_at = %s
                            WHERE id = %s
                            """,
                            (
                                parsed.title,
                                parsed.act_no,
                                parsed.year,
                                parsed.enacted_on,
                                parsed.kind,
                                parsed.language,
                                parsed.status,
                                parsed.status_evidence,
                                parsed.repealed_by,
                                parsed.repealed_by_kind,
                                current_time,
                                act_id,
                            ),
                        )
                    else:
                        cur.execute(
                            """
                            INSERT INTO acts (
                                source_url, title, act_no, year, enacted_on, kind,
                                language, status, status_evidence, repealed_by,
                                repealed_by_kind, crawled_at
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            RETURNING id
                            """,
                            (
                                url,
                                parsed.title,
                                parsed.act_no,
                                parsed.year,
                                parsed.enacted_on,
                                parsed.kind,
                                parsed.language,
                                parsed.status,
                                parsed.status_evidence,
                                parsed.repealed_by,
                                parsed.repealed_by_kind,
                                current_time,
                            ),
                        )
                        act_id = cur.fetchone()[0]

                    section_ids: list[int] = []
                    for sec in parsed.sections:
                        cur.execute(
                            """
                            INSERT INTO sections (act_id, number, heading, body, amendment_notes, position)
                            VALUES (%s, %s, %s, %s, %s, %s)
                            RETURNING id
                            """,
                            (
                                act_id,
                                sec.number,
                                sec.heading,
                                sec.body,
                                sec.amendment_notes,
                                sec.position,
                            ),
                        )
                        section_ids.append(cur.fetchone()[0])

                    new_chunks = chunk_act_sections(parsed, act_id=act_id, section_ids=section_ids)
                    for chunk in new_chunks:
                        cur.execute(
                            """
                            INSERT INTO chunks (id, section_id, act_id, part_index, text, index_version)
                            VALUES (%s, %s, %s, %s, %s, %s)
                            """,
                            (
                                chunk.id,
                                chunk.section_id,
                                chunk.act_id,
                                chunk.part_index,
                                chunk.text,
                                index_version,
                            ),
                        )
                    report.reindexed_chunks += len(new_chunks)
            conn.commit()

            if cache is not None and old_chunk_ids:
                report.invalidated_cache_keys += await cache.invalidate_chunks(old_chunk_ids)

    return report
