"""Playwright E2E tests against the real FastAPI app (fake pipeline) and Vite build."""

from __future__ import annotations

import socket
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.staticfiles import StaticFiles

from legal.answer.fixed_texts import (
    FIXED_TEXT_ADVICE_REFUSAL,
    FIXED_TEXT_NOT_IN_INDEX,
)
from legal.answer.pipeline import AnswerOutcome, AnswerPipeline
from legal.answer.schemas import (
    AnswerPayload,
    AnswerSentence,
    CitationMetadata,
    FeedbackRequest,
    QueryPlan,
    RetrievedChunk,
)
from legal.api.app import create_app
from legal.core.config import Settings

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

_ROOT = Path(__file__).resolve().parents[2]
_DIST = _ROOT / "frontend" / "dist"


def _chunk(
    chunk_id: str,
    *,
    act_title: str = "The Special Marriage Act, 1872",
    section_number: str = "11",
    section_text: str = "11. The marriage shall be solemnized in the presence of the Registrar.\n  Preserved spacing.",
    amendment_notes: str | None = "1 Substituted by Act V of 1980.",
    status: str = "no_repeal_notice_found",
    repealed_by: str | None = None,
    repealed_by_kind: str | None = None,
    repealing_instrument_identified: bool = True,
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk_id,
        section_id=11,
        act_id=25,
        text=section_text,
        score=0.95,
        metadata=CitationMetadata(
            chunk_id=chunk_id,
            act_id=25,
            act_title=act_title,
            act_no="III",
            year=1872,
            section_number=section_number,
            section_heading="Marriage how to be solemnized",
            section_text=section_text,
            amendment_notes=amendment_notes,
            source_url="http://bdlaws.minlaw.gov.bd/act-details-25.html",
            crawled_at=datetime(2026, 11, 29, tzinfo=UTC),
            status=status,
            status_evidence="Repealed notice" if status == "repeal_notice_found" else None,
            repealed_by=repealed_by,
            repealed_by_kind=repealed_by_kind,
            repealing_instrument_identified=repealing_instrument_identified,
        ),
    )


class _ScenarioRetriever:
    def retrieve(self, plan: QueryPlan, *, limit_per_list: int = 8) -> list[RetrievedChunk]:
        q = plan.standalone_query.lower()
        if "abstain" in q:
            return []
        if "repealed" in q:
            return [
                _chunk(
                    "c_rep",
                    act_title="Repealed Test Act, 1950",
                    section_number="4",
                    section_text="4. Repealed provision text applies here.",
                    status="repeal_notice_found",
                    repealed_by="2025/64",
                    repealed_by_kind="ordinance",
                    repealing_instrument_identified=True,
                )
            ]
        if "bangla" in q or "ধারা" in q:
            return [
                _chunk(
                    "c_bn",
                    act_title="বিশ্ববিদ্যালয় আইন, ২০২৪",
                    section_number="৫",
                    section_text="৫। বিশ্ববিদ্যালয় মঞ্জুরী কমিশন নির্দেশনা প্রদান করিবে।",
                    amendment_notes=None,
                )
            ]
        if "xss" in q:
            return [
                _chunk(
                    "c_xss",
                    section_text='11. Text <script>window.__x=1</script> and more text <img src=x onerror="window.__x=1">.',
                )
            ]
        return [_chunk("c_en")]


class _ScenarioLLM:
    def plan_query(self, question: str, history: list[Any]) -> QueryPlan:
        _ = history
        return QueryPlan(standalone_query=question, language="en")

    def generate_answer(self, question: str, chunks: list[RetrievedChunk]) -> AnswerPayload:
        q = question.lower()
        if "withhold" in q:
            return AnswerPayload(
                sentences=[
                    AnswerSentence(
                        sentence_text='This unvalidated claim cites "nonexistent hallucinated quote".',
                        cited_chunk_ids=[chunks[0].chunk_id],
                    )
                ]
            )
        if "repealed" in q:
            return AnswerPayload(
                sentences=[
                    AnswerSentence(
                        sentence_text='Section 4 states "Repealed provision text applies here".',
                        cited_chunk_ids=[chunks[0].chunk_id],
                    )
                ]
            )
        if "bangla" in q or "ধারা" in q:
            return AnswerPayload(
                sentences=[
                    AnswerSentence(
                        sentence_text='ধারা ৫ অনুযায়ী "বিশ্ববিদ্যালয় মঞ্জুরী কমিশন নির্দেশনা প্রদান করিবে"।',
                        cited_chunk_ids=["c_bn"],
                    )
                ]
            )
        if "xss" in q:
            return AnswerPayload(
                sentences=[
                    AnswerSentence(
                        sentence_text='Section 11 states "Text <script>window.__x=1</script> and more text".',
                        cited_chunk_ids=["c_xss"],
                    )
                ]
            )
        return AnswerPayload(
            sentences=[
                AnswerSentence(
                    sentence_text='Section 11 states "marriage shall be solemnized".',
                    cited_chunk_ids=[chunks[0].chunk_id],
                )
            ]
        )


@pytest.fixture(scope="module")
def e2e_server():
    if not _DIST.exists():
        pytest.skip("frontend/dist not built; run pnpm --dir frontend run build")

    feedback_log: list[dict[str, Any]] = []
    ops_state: dict[str, Any] = {"acts_parsed": 100}
    pipeline = AnswerPipeline(retriever=_ScenarioRetriever(), llm=_ScenarioLLM())

    def _ops_reader() -> dict[str, Any]:
        return {
            "crawl_pages": 100,
            "acts_parsed": ops_state["acts_parsed"],
            "kill_switch": False,
            "crawl_delay_seconds": 2.2,
            "pages_per_sec": 3.45,
            "error_rate": 0.025,
            "queue_length": 17,
        }

    def _feedback_writer(req: FeedbackRequest) -> None:
        feedback_log.append({"answer_id": req.answer_id, "rating": req.rating})

    app = create_app(
        settings=Settings(allowed_origins="http://127.0.0.1"),
        pipeline=pipeline,
        ops_reader=_ops_reader,
        feedback_writer=_feedback_writer,
    )
    app.mount("/", StaticFiles(directory=str(_DIST), html=True), name="static")

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    time.sleep(0.5)
    try:
        yield f"http://127.0.0.1:{port}", feedback_log, ops_state
    finally:
        server.should_exit = True
        thread.join(timeout=3)


@pytest.mark.e2e
def test_e2e_answered_streams_and_opens_drawer(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")
        assert "Searching the 100-Act sample" in page.inner_text(".scope-banner")

        page.get_by_label("Legal question").fill("How many witnesses under Section 11?")
        page.get_by_role("button", name="Ask").click()
        pill = page.locator(".cite-pill").first
        assert pill.get_attribute("title") == "The Special Marriage Act, 1872 — Sec 11"
        pill.click()

        drawer = page.get_by_label("Source citation drawer").inner_text()
        assert "11. The marriage shall be solemnized in the presence of the Registrar." in drawer
        assert "1 Substituted by Act V of 1980." in drawer
        assert "No repeal notice found as of crawl date" in drawer
        assert "2026-11-29" in drawer
        assert "View official bdlaws source" in drawer
        assert "Not legal advice." in drawer
        browser.close()


@pytest.mark.e2e
def test_e2e_withheld_hides_unvalidated_sentence(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")
        page.get_by_label("Legal question").fill("withhold unvalidated test")
        page.get_by_role("button", name="Ask").click()
        page.locator(".notice-box").wait_for()
        body = page.inner_text("main")
        assert FIXED_TEXT_NOT_IN_INDEX in body
        assert "This unvalidated claim cites" not in body
        browser.close()


@pytest.mark.e2e
def test_e2e_abstained_and_refused_fixed_texts(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")
        page.get_by_label("Legal question").fill("abstain topic")
        page.get_by_role("button", name="Ask").click()
        page.locator(".notice-box").first.wait_for()
        assert FIXED_TEXT_NOT_IN_INDEX in page.inner_text("main")

        page.get_by_label("Legal question").fill("Should I sue my landlord?")
        page.get_by_role("button", name="Ask").click()
        page.wait_for_timeout(300)
        assert FIXED_TEXT_ADVICE_REFUSAL in page.inner_text("main")
        browser.close()


@pytest.mark.e2e
def test_e2e_repealed_act_badge(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")
        page.get_by_label("Include repealed statutes when explicitly needed").check()
        page.get_by_label("Legal question").fill("repealed act test")
        page.get_by_role("button", name="Ask").click()
        page.locator(".cite-pill.repealed").first.click()
        drawer = page.get_by_label("Source citation drawer").inner_text()
        assert "repeal notice found, naming 2025/64, ordinance" in drawer
        browser.close()


@pytest.mark.e2e
def test_e2e_bangla_content_display_renders(e2e_server) -> None:
    """Verify Bangla statute content and drawer text display cleanly (Bangla questions are refused in v1 per D18)."""
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")
        page.get_by_label("Legal question").fill("What does the Bangla Act say?")
        page.get_by_role("button", name="Ask").click()
        page.locator(".cite-pill").first.click()
        assert "বিশ্ববিদ্যালয় মঞ্জুরী কমিশন" in page.inner_text("main")
        assert "৫। বিশ্ববিদ্যালয় মঞ্জুরী কমিশন নির্দেশনা প্রদান করিবে।" in page.get_by_label(
            "Source citation drawer"
        ).inner_text()
        browser.close()


@pytest.mark.e2e
def test_e2e_feedback_buttons_post_request(e2e_server) -> None:
    base_url, feedback_log, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")
        page.get_by_label("Legal question").fill("Section 11 witnesses")
        page.get_by_role("button", name="Ask").click()
        with page.expect_request("**/api/feedback") as req_info:
            page.get_by_role("button", name="Thumbs up").click()
        assert req_info.value.method == "POST"
        assert feedback_log[-1]["rating"] == 1
        browser.close()


@pytest.mark.e2e
def test_e2e_ops_panel_metrics(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")
        page.get_by_role("button", name="Crawler Ops").click()
        banner = page.inner_text(".scope-banner")
        assert "Pages/sec: 3.45" in banner
        assert "Error rate: 2.5%" in banner
        assert "Queue length: 17" in banner
        browser.close()


@pytest.mark.e2e
def test_e2e_xss_section_text_renders_as_plain_text(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")
        page.get_by_label("Legal question").fill("xss section test")
        page.get_by_role("button", name="Ask").click()
        page.locator(".cite-pill").first.click()
        drawer = page.get_by_label("Source citation drawer").inner_text()
        assert "<script>window.__x=1</script>" in drawer
        assert '<img src=x onerror="window.__x=1">' in drawer
        assert page.evaluate("() => window.__x") is None
        browser.close()


@pytest.mark.e2e
def test_e2e_scope_banner_uses_api_act_count(e2e_server) -> None:
    base_url, _, ops_state = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        try:
            page.goto(base_url, wait_until="networkidle")
            assert "Searching the 100-Act sample" in page.inner_text(".scope-banner")

            ops_state["acts_parsed"] = 250
            page.reload(wait_until="networkidle")
            assert "Searching 250 indexed Acts" in page.inner_text(".scope-banner")
        finally:
            ops_state["acts_parsed"] = 100
        browser.close()


# Keep unused import referenced cleanly for type checkers.
_ = AnswerOutcome
