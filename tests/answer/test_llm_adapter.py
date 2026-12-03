"""Tests for OpenAILLM adapter: SpendLedger, structured output fallback, 429 Retry-After, RPM/TPM bucket, and token budget."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from openai import BadRequestError, RateLimitError
from pydantic import ValidationError

from legal.answer.llm import (
    OpenAILLM,
    PromptBudgetError,
    TokenBucketRateLimiter,
    build_openai_llm,
    fit_chunks_to_token_budget,
)
from legal.answer.schemas import CitationMetadata, RetrievedChunk
from legal.core.config import Settings
from legal.core.ledger import ModelPrice, PriceNotConfiguredError, SpendLedger


def _make_chunk(cid: str, text: str) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=cid,
        act_id=1,
        section_id=1,
        text=text,
        score=1.0,
        metadata=CitationMetadata(
            chunk_id=cid,
            act_id=1,
            act_title="The Test Act, 1930",
            act_no="I",
            year=1930,
            section_number="3",
            section_heading="Heading",
            source_url="https://bdlaws.minlaw.gov.bd/act-details-1.html",
            crawled_at=datetime(2026, 12, 2, tzinfo=UTC),
            status="no_repeal_notice_found",
        ),
    )


def _fake_resp(model: str, content: str, *, in_tok: int = 10, out_tok: int = 5) -> Any:
    return SimpleNamespace(
        model=model,
        usage=SimpleNamespace(prompt_tokens=in_tok, completion_tokens=out_tok),
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
    )


def test_unpriced_llm_is_refused_without_api_call(tmp_path: Path) -> None:
    cfg = Settings(
        llm_api_key="sk-test",
        llm_model="gpt-4o-mini",
        llm_price_input_per_1m=None,
        spend_ledger_path=str(tmp_path / "ledger.jsonl"),
    )
    with pytest.raises(PriceNotConfiguredError):
        build_openai_llm(cfg)


def test_structured_output_fallback_json_schema_to_json_object_with_one_retry(tmp_path: Path) -> None:
    ledger = SpendLedger(
        tmp_path / "ledger.jsonl",
        prices={"gpt-4o-mini": ModelPrice(input_per_1m=0.15, output_per_1m=0.60)},
        daily_cap_usd=1.0,
    )
    calls: list[dict[str, Any]] = []

    class FakeCompletions:
        def create(self, **kwargs: Any) -> Any:
            calls.append(kwargs)
            rf_type = kwargs["response_format"]["type"]
            if rf_type == "json_schema":
                req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
                resp = httpx.Response(400, request=req)
                raise BadRequestError("json_schema response_format unsupported", response=resp, body=None)
            # First json_object attempt returns invalid JSON; second succeeds.
            if len(calls) == 2:
                return _fake_resp("gpt-4o-mini", "{not valid json")
            return _fake_resp(
                "gpt-4o-mini",
                '{"standalone_query": "Section 3 of Test Act", "targets": [], "ask_about_repeal": false, "language": "en"}',
            )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
    llm = OpenAILLM(api_key="sk-test", model="gpt-4o-mini", ledger=ledger, client=fake_client)
    plan = llm.plan_query("Section 3 of Test Act", [])
    assert plan.standalone_query == "Section 3 of Test Act"
    assert llm.structured_output_mode_used == "json_object"
    assert len(calls) == 3

    # Negative control: two consecutive invalid JSON payloads fail after ONE retry.
    class AlwaysBadCompletions:
        def __init__(self) -> None:
            self.n = 0

        def create(self, **kwargs: Any) -> Any:
            self.n += 1
            return _fake_resp("gpt-4o-mini", "{bad")

    bad_client = SimpleNamespace(chat=SimpleNamespace(completions=AlwaysBadCompletions()))
    bad_llm = OpenAILLM(api_key="sk-test", model="gpt-4o-mini", ledger=ledger, client=bad_client)
    with pytest.raises(ValidationError):
        bad_llm.plan_query("Section 3", [])
    assert bad_client.chat.completions.n == 2


def test_fake_429_honors_retry_after_and_negative_control_exceeds_retries(tmp_path: Path) -> None:
    ledger = SpendLedger(
        tmp_path / "ledger.jsonl",
        prices={"gpt-4o-mini": ModelPrice(input_per_1m=0.15, output_per_1m=0.60)},
        daily_cap_usd=1.0,
    )
    sleeps: list[float] = []

    class Fake429ThenOk:
        def __init__(self) -> None:
            self.attempts = 0

        def create(self, **kwargs: Any) -> Any:
            self.attempts += 1
            if self.attempts <= 2:
                req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
                resp = httpx.Response(429, headers={"Retry-After": "1.5"}, request=req)
                raise RateLimitError("rate limited", response=resp, body=None)
            return _fake_resp(
                "gpt-4o-mini",
                '{"standalone_query": "q", "targets": [], "ask_about_repeal": false, "language": "en"}',
            )

    llm = OpenAILLM(
        api_key="sk-test",
        model="gpt-4o-mini",
        ledger=ledger,
        max_429_retries=2,
        client=SimpleNamespace(chat=SimpleNamespace(completions=Fake429ThenOk())),
        sleep_fn=sleeps.append,
    )
    plan = llm.plan_query("q", [])
    assert plan.standalone_query == "q"
    assert llm.retry_429_count == 2
    assert sleeps == [1.5, 1.5]

    # Negative control: 429 exceeding max_429_retries raises RateLimitError.
    class Always429:
        def create(self, **kwargs: Any) -> Any:
            req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
            resp = httpx.Response(429, headers={"Retry-After": "0.5"}, request=req)
            raise RateLimitError("still rate limited", response=resp, body=None)

    sleeps_fail: list[float] = []
    failing_llm = OpenAILLM(
        api_key="sk-test",
        model="gpt-4o-mini",
        ledger=ledger,
        max_429_retries=2,
        client=SimpleNamespace(chat=SimpleNamespace(completions=Always429())),
        sleep_fn=sleeps_fail.append,
    )
    with pytest.raises(RateLimitError):
        failing_llm.plan_query("q", [])
    assert failing_llm.retry_429_count == 3
    assert sleeps_fail == [0.5, 0.5]


def test_token_bucket_rate_limiter_enforces_rpm_and_tpm() -> None:
    now = [0.0]
    sleeps: list[float] = []

    def fake_clock() -> float:
        return now[0]

    def fake_sleep(sec: float) -> None:
        sleeps.append(sec)
        now[0] += sec

    limiter = TokenBucketRateLimiter(rpm=2, tpm=100, clock=fake_clock, sleep_fn=fake_sleep)
    limiter.acquire(50)
    assert sleeps == []
    limiter.acquire(50)
    assert sleeps == []
    # Negative control: 3rd request immediately hits RPM/TPM bucket and sleeps deterministically.
    limiter.acquire(50)
    assert len(sleeps) >= 1 and sum(sleeps) > 0.0


def test_oversize_prompt_limits_chunks_without_mid_sentence_cut_and_negative_control() -> None:
    s1 = "First complete statutory sentence. Second complete statutory sentence."
    s2 = "Third complete statutory sentence. Fourth complete statutory sentence."
    s3 = "Fifth complete statutory sentence. " * 20
    chunks = [_make_chunk("c1", s1), _make_chunk("c2", s2), _make_chunk("c3", s3)]

    kept = fit_chunks_to_token_budget(
        chunks,
        system_prompt="System prompt",
        user_query="What does section 3 say?",
        max_prompt_tokens=220,
    )
    assert [c.chunk_id for c in kept] == ["c1", "c2"]
    assert kept[0].text == s1
    assert kept[1].text == s2

    # Negative control: budget too small for even 1 chunk refuses instead of slicing text mid-sentence.
    with pytest.raises(PromptBudgetError):
        fit_chunks_to_token_budget(
            [_make_chunk("c3", s3)],
            system_prompt="System prompt",
            user_query="What does section 3 say?",
            max_prompt_tokens=80,
        )
