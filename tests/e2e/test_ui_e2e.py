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
    ClarifyQuestion,
    ClarifyResponse,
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
        clarify_fn=lambda _q: ClarifyResponse(
            questions=[
                ClarifyQuestion(id="q1", question="Which year?", choices=[]),
                ClarifyQuestion(
                    id="q2",
                    question="Which Act?",
                    choices=["The Special Marriage Act, 1872", "The Contract Act, 1872"],
                ),
            ]
        ),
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
        page.get_by_label("Scope and coverage").click()
        assert "Searching the 100-Act sample" in page.inner_text(".scope-banner")

        page.get_by_label("Legal question").fill("How many witnesses under Section 11?")
        page.get_by_role("button", name="Ask", exact=True).click()
        pill = page.locator(".cite-pill").first
        assert pill.get_attribute("title") == "The Special Marriage Act, 1872 — Sec 11"
        assert pill.inner_text() == "[1]"
        pill.click()

        drawer = page.get_by_label("Source citation drawer").inner_text()
        assert "11. The marriage shall be solemnized in the presence of the Registrar." in drawer
        assert "1 Substituted by Act V of 1980." in drawer
        assert "No repeal notice found as of crawl date" in drawer
        assert "2026-11-29" in drawer
        assert "View official bdlaws source" in drawer
        assert "Not legal advice." in page.inner_text(".composer-disclaimer")
        browser.close()


@pytest.mark.e2e
def test_e2e_withheld_hides_unvalidated_sentence(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")
        page.get_by_label("Legal question").fill("withhold unvalidated test")
        page.get_by_role("button", name="Ask", exact=True).click()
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
        page.get_by_role("button", name="Ask", exact=True).click()
        page.locator(".notice-box").first.wait_for()
        assert FIXED_TEXT_NOT_IN_INDEX in page.inner_text("main")

        page.get_by_label("Legal question").fill("Should I sue my landlord?")
        page.get_by_role("button", name="Ask", exact=True).click()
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
        page.get_by_role("button", name="Crawler Ops").click()
        page.get_by_label("Always include").check()
        page.get_by_role("button", name="Crawler Ops").click()
        page.get_by_label("Legal question").fill("repealed act test")
        page.get_by_role("button", name="Ask", exact=True).click()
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
        page.get_by_role("button", name="Ask", exact=True).click()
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
        page.get_by_role("button", name="Ask", exact=True).click()
        with page.expect_response("**/api/feedback") as resp_info:
            page.get_by_role("button", name="Thumbs up").click()
        assert resp_info.value.request.method == "POST"
        assert resp_info.value.status == 200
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
        popover = page.inner_text(".menu-popover")
        assert "Pages/sec: 3.45" in popover
        assert "Error rate: 2.5%" in popover
        assert "Queue length: 17" in popover
        browser.close()


@pytest.mark.e2e
def test_e2e_xss_section_text_renders_as_plain_text(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")
        page.get_by_label("Legal question").fill("xss section test")
        page.get_by_role("button", name="Ask", exact=True).click()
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
            assert "100-Act sample" in page.inner_text(".scope-badge")

            ops_state["acts_parsed"] = 250
            page.reload(wait_until="networkidle")
            assert "250 indexed Acts" in page.inner_text(".scope-badge")
        finally:
            ops_state["acts_parsed"] = 100
        browser.close()


@pytest.mark.e2e
def test_e2e_claude_layout_centered_then_docked_and_overflow_viewport(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.goto(base_url, wait_until="networkidle")

        assert page.locator(".chat-column").get_attribute("data-layout-state") == "centered"
        centered_box = page.locator(".composer-card").bounding_box()
        assert centered_box is not None
        assert centered_box["y"] > 120

        for idx in range(5):
            page.get_by_label("Legal question").fill(f"Section 11 witnesses turn {idx}")
            page.get_by_role("button", name="Ask", exact=True).click()
            page.locator(".turn-group").nth(idx).locator(".status-chip").first.wait_for()

        assert page.locator(".chat-column").get_attribute("data-layout-state") == "docked"
        docked_box = page.locator(".composer-card").bounding_box()
        assert docked_box is not None
        assert docked_box["y"] >= 0
        assert docked_box["y"] + docked_box["height"] <= 800
        assert docked_box["y"] > centered_box["y"]
        browser.close()


@pytest.mark.e2e
def test_e2e_streaming_sentence_by_sentence_and_stop_aborts(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")

        # 1. Multi-sentence stream renders sentence by sentence with [1] [2]
        page.route(
            "**/api/ask",
            lambda r: r.fulfill(
                status=200,
                content_type="text/event-stream",
                body=(
                    'event: sentence\ndata: {"index": 0, "sentence_text": "First streamed sentence.", "citations": [{"chunk_id": "c1", "act_id": 3, "act_title": "The Special Marriage Act, 1872", "act_no": "III", "year": 1872, "section_number": "11", "section_heading": "Solemnization", "section_text": "11. First streamed sentence.", "amendment_notes": null, "source_url": "http://bdlaws.minlaw.gov.bd/act-details-25.html", "crawled_at": "2026-11-29T00:00:00Z", "status": "no_repeal_notice_found", "status_evidence": null, "repealed_by": null}]}\n\n'
                    'event: sentence\ndata: {"index": 1, "sentence_text": "Second streamed sentence.", "citations": [{"chunk_id": "c2", "act_id": 3, "act_title": "The Special Marriage Act, 1872", "act_no": "III", "year": 1872, "section_number": "12", "section_heading": "Place", "section_text": "12. Second streamed sentence.", "amendment_notes": null, "source_url": "http://bdlaws.minlaw.gov.bd/act-details-25.html", "crawled_at": "2026-11-29T00:00:00Z", "status": "no_repeal_notice_found", "status_evidence": null, "repealed_by": null}]}\n\n'
                    'event: done\ndata: {"mode": "answered", "withheld_reason": null, "cache_hit": false, "rerank_fallback": false, "not_legal_advice": "Not legal advice."}\n\n'
                ),
            ),
        )
        page.get_by_label("Legal question").fill("Multi sentence test")
        page.get_by_role("button", name="Ask", exact=True).click()
        assert page.locator(".cite-pill").nth(0).inner_text() == "[1]"
        assert page.locator(".cite-pill").nth(1).inner_text() == "[2]"
        page.unroute("**/api/ask")

        # 2. Stop aborts an in-flight request
        held_routes: list[Any] = []
        page.route("**/api/ask", lambda r: held_routes.append(r))
        page.get_by_label("Legal question").fill("Abort test")
        page.get_by_role("button", name="Ask", exact=True).click()

        stop_btn = page.get_by_role("button", name="Stop")
        stop_btn.wait_for()
        stop_btn.click()
        page.locator(".status-chip", has_text="Stopped").wait_for()
        page.unroute("**/api/ask")
        browser.close()


@pytest.mark.e2e
def test_e2e_abstain_refusal_repeal_styles_and_error_retry(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")

        page.get_by_label("Legal question").fill("abstain topic")
        page.get_by_role("button", name="Ask", exact=True).click()
        page.locator(".callout-abstain").wait_for()
        assert "Try naming the Act or section number." in page.inner_text(".callout-abstain")

        page.get_by_label("Legal question").fill("Should I sue my landlord?")
        page.get_by_role("button", name="Ask", exact=True).click()
        page.locator(".callout-refusal").wait_for()

        # Simulate 429 then Retry
        page.route("**/api/ask", lambda r: r.fulfill(status=429, body="Too Many Requests"))
        page.get_by_label("Legal question").fill("Section 11 witnesses")
        page.get_by_role("button", name="Ask", exact=True).click()
        page.locator(".callout-error").wait_for()
        page.unroute("**/api/ask")
        page.get_by_role("button", name="Retry").click()
        page.locator(".turn-group").nth(2).locator(".cite-pill").wait_for()
        browser.close()


@pytest.mark.e2e
def test_e2e_new_chat_rename_reload_persistence_and_xss_title(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.goto(base_url, wait_until="networkidle")

        page.get_by_label("Legal question").fill("Section 11 witnesses")
        page.get_by_role("button", name="Ask", exact=True).click()
        page.locator(".cite-pill").first.wait_for()

        page.get_by_label("Toggle conversations").click()
        page.locator('button[aria-label^="Rename "]').first.click()
        xss_title = '<img src=x onerror="window.__xssTitle=1">'
        page.get_by_label("Rename conversation").fill(xss_title)
        page.get_by_label("Save title").click()

        page.reload(wait_until="networkidle")
        page.get_by_label("Toggle conversations").click()
        assert xss_title in page.inner_text(".sidebar-list")
        assert page.evaluate("() => window.__xssTitle") is None

        page.get_by_role("button", name="+ New chat").click()
        assert page.locator(".chat-column").get_attribute("data-layout-state") == "centered"
        browser.close()


@pytest.mark.e2e
def test_e2e_localstorage_throws_fallback(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.add_init_script(
            """
            Storage.prototype.getItem = () => { throw new Error('blocked'); };
            Storage.prototype.setItem = () => { throw new Error('quota'); };
            """
        )
        page.goto(base_url, wait_until="networkidle")
        page.get_by_label("Legal question").fill("Section 11 witnesses")
        page.get_by_role("button", name="Ask", exact=True).click()
        page.locator(".cite-pill").first.wait_for()
        assert "marriage shall be solemnized" in page.inner_text("main")
        browser.close()


@pytest.mark.e2e
def test_e2e_mobile_375px_keyboard_shrink_and_no_horizontal_scroll(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 375, "height": 812})
        page.goto(base_url, wait_until="networkidle")
        assert page.evaluate("() => document.documentElement.scrollWidth <= 375") is True

        page.get_by_label("Legal question").fill("Section 11 witnesses")
        page.get_by_role("button", name="Ask", exact=True).click()
        page.locator(".cite-pill").first.wait_for()

        # Simulate mobile on-screen keyboard shrinking viewport height to 420px
        page.set_viewport_size({"width": 375, "height": 420})
        box = page.get_by_label("Legal question").bounding_box()
        assert box is not None
        assert box["y"] >= 0
        assert box["y"] + box["height"] <= 420
        assert page.evaluate("() => document.documentElement.scrollWidth <= 375") is True
        browser.close()


@pytest.mark.e2e
def test_e2e_context_preview_indicator_and_repeal_chip(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")

        # Composer no longer shows old checkbox or Follow-up turns label
        assert page.locator(".composer-card").inner_text().find("Follow-up turns:") == -1
        assert page.locator(".context-indicator").inner_text().startswith("Context 0/3")

        page.get_by_label("Legal question").fill("How many witnesses under Section 11?")
        page.get_by_role("button", name="Ask", exact=True).click()
        page.locator(".cite-pill").first.wait_for()

        # After 1 exchange (user + assistant = 2 turns), preview shows Context 2/3
        page.get_by_label("Legal question").fill("what is the penalty?")
        page.locator(".context-indicator", has_text="Follow-up: uses previous turn").wait_for()
        assert "Context 2/3" in page.locator(".context-indicator").inner_text()

        # Naming a new Act updates indicator to starts fresh
        page.get_by_label("Legal question").fill("cyber security act")
        page.locator(".context-indicator", has_text="New topic: starts fresh").wait_for()

        # Auto repeal keyword shows repeal chip on answer
        page.get_by_label("Legal question").fill("repealed act test")
        page.get_by_role("button", name="Ask", exact=True).click()
        page.locator(".status-chip", has_text="Including repealed statutes").wait_for()
        browser.close()


@pytest.mark.e2e
def test_e2e_hitl_clarify_skip_and_answer(e2e_server) -> None:
    base_url, _, _ = e2e_server
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")

        page.get_by_label("Legal question").fill("Section 11 witnesses")
        page.get_by_role("button", name="Ask me to clarify").click()
        page.get_by_label("Clarifying questions").wait_for()

        # Skip the first question and pick choice for the second
        page.get_by_role("button", name="Skip").first.click()
        page.get_by_role("button", name="The Special Marriage Act, 1872").click()
        page.get_by_role("button", name="Submit with answers").click()

        page.locator(".cite-pill").first.wait_for()
        assert "marriage shall be solemnized" in page.inner_text("main")
        browser.close()


# Keep unused import referenced cleanly for type checkers.
_ = AnswerOutcome
