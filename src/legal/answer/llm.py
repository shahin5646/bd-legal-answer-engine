"""OpenAI-compatible LLM adapter with SpendLedger, 429 Retry-After, RPM/TPM bucket, and token budget."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Sequence
from typing import Any, TypeVar

from openai import APIStatusError, BadRequestError, OpenAI, RateLimitError
from pydantic import BaseModel, ValidationError

from legal.answer.interfaces import (
    ANSWER_SYSTEM_PROMPT,
    DEFAULT_LLM_TEMPERATURE,
    PLANNER_SYSTEM_PROMPT,
    build_fenced_context,
)
from legal.answer.schemas import AnswerPayload, HistoryTurn, QueryPlan, RetrievedChunk
from legal.core.config import Settings
from legal.core.ledger import ModelPrice, SpendLedger, verify_model_identity
from legal.core.security import fence_untrusted_text

logger = logging.getLogger(__name__)

_T = TypeVar("_T", bound=BaseModel)


class PromptBudgetError(ValueError):
    """Raised when the prompt cannot fit within LLM_MAX_PROMPT_TOKENS without truncating chunks."""


def estimate_tokens(text: str) -> int:
    """Deterministic character-based token estimate (~4 chars/token)."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def fit_chunks_to_token_budget(
    chunks: Sequence[RetrievedChunk],
    *,
    system_prompt: str,
    user_query: str,
    max_prompt_tokens: int,
) -> list[RetrievedChunk]:
    """Select ranked chunks fitting within ``max_prompt_tokens`` without cutting chunk text."""
    base_tokens = estimate_tokens(system_prompt) + estimate_tokens(user_query) + 32
    if base_tokens > max_prompt_tokens:
        raise PromptBudgetError(
            f"Base prompt ({base_tokens} est. tokens) exceeds LLM_MAX_PROMPT_TOKENS={max_prompt_tokens}."
        )

    kept: list[RetrievedChunk] = []
    used = base_tokens
    for chunk in chunks:
        fenced = fence_untrusted_text(chunk.text, source_id=chunk.chunk_id)
        chunk_tokens = estimate_tokens(fenced) + 4
        if used + chunk_tokens > max_prompt_tokens:
            break
        kept.append(chunk)
        used += chunk_tokens

    if chunks and not kept:
        raise PromptBudgetError(
            f"No chunks fit within LLM_MAX_PROMPT_TOKENS={max_prompt_tokens} without truncating text."
        )
    return kept


class TokenBucketRateLimiter:
    """Dual RPM + TPM token bucket rate limiter with injectable clock and sleep."""

    def __init__(
        self,
        *,
        rpm: int = 60,
        tpm: int = 60000,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.rpm = max(1, rpm)
        self.tpm = max(1, tpm)
        self._clock = clock
        self._sleep = sleep_fn
        self._req_tokens = float(self.rpm)
        self._tok_tokens = float(self.tpm)
        self._last_refill = self._clock()
        self.total_wait_seconds = 0.0

    def _refill(self) -> None:
        now = self._clock()
        elapsed = max(0.0, now - self._last_refill)
        self._last_refill = now
        self._req_tokens = min(float(self.rpm), self._req_tokens + elapsed * (self.rpm / 60.0))
        self._tok_tokens = min(float(self.tpm), self._tok_tokens + elapsed * (self.tpm / 60.0))

    def acquire(self, estimated_tokens: int) -> None:
        """Wait until 1 request token and ``estimated_tokens`` TPM tokens are available."""
        needed_tok = float(min(max(1, estimated_tokens), self.tpm))
        while True:
            self._refill()
            if self._req_tokens >= 1.0 and self._tok_tokens >= needed_tok:
                self._req_tokens -= 1.0
                self._tok_tokens -= needed_tok
                return
            req_wait = (
                (1.0 - self._req_tokens) / (self.rpm / 60.0) if self._req_tokens < 1.0 else 0.0
            )
            tok_wait = (
                (needed_tok - self._tok_tokens) / (self.tpm / 60.0)
                if self._tok_tokens < needed_tok
                else 0.0
            )
            wait_s = max(req_wait, tok_wait, 0.01)
            self.total_wait_seconds += wait_s
            self._sleep(wait_s)


def _make_strict_schema_node(node: Any) -> Any:
    if isinstance(node, dict):
        out = {k: _make_strict_schema_node(v) for k, v in node.items()}
        if out.get("type") == "object" or "properties" in out:
            props = out.get("properties", {})
            out["additionalProperties"] = False
            out["required"] = list(props.keys())
        return out
    if isinstance(node, list):
        return [_make_strict_schema_node(x) for x in node]
    return node


def _strict_json_schema(model_cls: type[BaseModel]) -> dict[str, Any]:
    return _make_strict_schema_node(model_cls.model_json_schema())


def _extract_retry_after(exc: BaseException, attempt: int) -> float:
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None) if resp is not None else None
    if headers:
        for k, v in headers.items():
            if k.lower() == "retry-after":
                try:
                    return max(0.0, float(v))
                except (TypeError, ValueError):
                    break
    return float(min(30.0, 2.0 * (2**attempt)))


def _is_429_error(exc: BaseException) -> bool:
    if isinstance(exc, RateLimitError):
        return True
    if getattr(exc, "status_code", None) == 429:
        return True
    resp = getattr(exc, "response", None)
    return getattr(resp, "status_code", None) == 429


def _is_schema_unsupported_error(exc: BaseException) -> bool:
    if not isinstance(exc, (BadRequestError, APIStatusError)):
        status = getattr(exc, "status_code", None)
        if status not in (400, 422):
            return False
    msg = str(exc).lower()
    return any(tok in msg for tok in ("json_schema", "response_format", "strict", "schema"))


class OpenAILLM:
    """OpenAI-compatible LLMProtocol implementation guarded by SpendLedger & token buckets."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        ledger: SpendLedger,
        base_url: str = "https://api.openai.com/v1",
        timeout_seconds: float = 60.0,
        rpm: int = 60,
        tpm: int = 60000,
        max_prompt_tokens: int = 6000,
        max_429_retries: int = 3,
        client: Any | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.model = model
        self._ledger = ledger
        self._max_prompt_tokens = max_prompt_tokens
        self._max_429_retries = max_429_retries
        self._sleep = sleep_fn
        self._rate_limiter = TokenBucketRateLimiter(rpm=rpm, tpm=tpm, clock=clock, sleep_fn=sleep_fn)
        self._client = client or OpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout_seconds,
            max_retries=0,
        )
        self._prefer_json_object = False
        self.structured_output_mode_used: str | None = None
        self.retry_429_count = 0
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.total_cost_usd = 0.0
        self.call_count = 0
        self.total_pacing_wait_seconds = 0.0
        self.total_model_time_seconds = 0.0

    def _call_with_429_retry(self, kwargs: dict[str, Any], est_tokens: int) -> Any:
        price = self._ledger.require_price(self.model)
        est_cost = (est_tokens / 1_000_000.0) * price.input_per_1m
        self._ledger.check_budget(self.model, estimated_cost_usd=est_cost)

        for attempt in range(self._max_429_retries + 1):
            wait_before = self._rate_limiter.total_wait_seconds
            self._rate_limiter.acquire(est_tokens)
            self.total_pacing_wait_seconds += self._rate_limiter.total_wait_seconds - wait_before
            t0 = time.perf_counter()
            try:
                resp = self._client.chat.completions.create(**kwargs)
                self.total_model_time_seconds += time.perf_counter() - t0
                return resp
            except Exception as exc:
                self.total_model_time_seconds += time.perf_counter() - t0
                if _is_429_error(exc):
                    self.retry_429_count += 1
                    if attempt < self._max_429_retries:
                        delay = _extract_retry_after(exc, attempt)
                        logger.warning(
                            "429 rate limit for model=%s (attempt %d/%d); sleeping %.2fs",
                            self.model,
                            attempt + 1,
                            self._max_429_retries,
                            delay,
                        )
                        self.total_pacing_wait_seconds += delay
                        self._sleep(delay)
                        continue
                raise

    def _invoke_structured(
        self,
        *,
        purpose: str,
        system_prompt: str,
        user_prompt: str,
        model_cls: type[_T],
        temperature: float,
    ) -> _T:
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        est_tokens = estimate_tokens(system_prompt) + estimate_tokens(user_prompt) + 256

        def _run_mode(use_json_schema: bool, active_messages: list[dict[str, str]]) -> _T:
            if use_json_schema:
                resp_format: dict[str, Any] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": model_cls.__name__,
                        "strict": True,
                        "schema": _strict_json_schema(model_cls),
                    },
                }
                mode_label = "json_schema"
            else:
                resp_format = {"type": "json_object"}
                mode_label = "json_object"

            resp = self._call_with_429_retry(
                {
                    "model": self.model,
                    "messages": active_messages,
                    "temperature": temperature,
                    "response_format": resp_format,
                },
                est_tokens,
            )
            returned_model = str(getattr(resp, "model", "") or "")
            verify_model_identity(self.model, returned_model)

            usage = getattr(resp, "usage", None)
            in_tok = int(getattr(usage, "prompt_tokens", 0) or est_tokens)
            out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
            cost = self._ledger.record(
                model=self.model,
                purpose=purpose,
                input_tokens=in_tok,
                output_tokens=out_tok,
            )
            self.total_input_tokens += in_tok
            self.total_output_tokens += out_tok
            self.total_cost_usd += cost
            self.call_count += 1
            self.structured_output_mode_used = mode_label

            raw_content = (resp.choices[0].message.content or "").strip()
            return model_cls.model_validate_json(raw_content)

        if not self._prefer_json_object:
            try:
                return _run_mode(True, messages)
            except (ValidationError, json.JSONDecodeError) as first_err:
                logger.warning("json_schema validation failed once (%s); retrying", first_err)
                retry_msgs = messages + [
                    {
                        "role": "user",
                        "content": f"Your previous JSON failed schema validation: {first_err}. Return valid JSON only.",
                    }
                ]
                return _run_mode(True, retry_msgs)
            except Exception as exc:
                if _is_schema_unsupported_error(exc):
                    logger.info("json_schema unsupported for %s; falling back to json_object", self.model)
                    self._prefer_json_object = True
                else:
                    raise

        try:
            return _run_mode(False, messages)
        except (ValidationError, json.JSONDecodeError) as first_err:
            logger.warning("json_object validation failed once (%s); retrying once", first_err)
            retry_msgs = messages + [
                {
                    "role": "user",
                    "content": f"Your previous JSON failed validation: {first_err}. Return ONLY valid JSON matching the schema.",
                }
            ]
            return _run_mode(False, retry_msgs)

    def plan_query(self, question: str, history: list[HistoryTurn]) -> QueryPlan:
        """Rewrite follow-ups and extract Act/section targets via structured LLM output."""
        hist_text = "\n".join(f"{t.role}: {t.content}" for t in history)
        user_prompt = (
            f"History:\n{hist_text or '(none)'}\n\n"
            f"Question: {question}\n\n"
            "Return JSON with fields: standalone_query (string), targets (list of "
            "{act_name, year, section_number}), ask_about_repeal (bool), language ('en' or 'bn')."
        )
        return self._invoke_structured(
            purpose="llm_plan_query",
            system_prompt=PLANNER_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            model_cls=QueryPlan,
            temperature=0.0,
        )

    def generate_answer(
        self,
        standalone_query: str,
        chunks: list[RetrievedChunk],
        *,
        temperature: float = DEFAULT_LLM_TEMPERATURE,
    ) -> AnswerPayload:
        """Generate structured AnswerPayload grounded in fenced chunks within token budget."""
        user_header = (
            f"Question: {standalone_query}\n\n"
            "Return JSON with fields: sentences (list of {sentence_text, cited_chunk_ids}), "
            "abstained (bool). Every sentence must cite chunk_ids from the provided passages "
            "and use verbatim quotes where quoting statutory text."
        )
        fitted_chunks = fit_chunks_to_token_budget(
            chunks,
            system_prompt=ANSWER_SYSTEM_PROMPT,
            user_query=user_header,
            max_prompt_tokens=self._max_prompt_tokens,
        )
        fenced = build_fenced_context(fitted_chunks)
        user_prompt = f"{user_header}\n\nPassages:\n{fenced}"
        return self._invoke_structured(
            purpose="llm_generate_answer",
            system_prompt=ANSWER_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            model_cls=AnswerPayload,
            temperature=temperature,
        )


def build_openai_llm(settings: Settings, *, model_override: str | None = None) -> OpenAILLM:
    """Build SpendLedger-guarded OpenAILLM from Settings (refuses if price is unset)."""
    from pathlib import Path

    model = (model_override or settings.llm_model or "").strip() or "gpt-4o-mini"
    prices: dict[str, ModelPrice] = {}
    if settings.llm_price_input_per_1m is not None:
        prices[model] = ModelPrice(
            input_per_1m=settings.llm_price_input_per_1m,
            output_per_1m=settings.llm_price_output_per_1m or 0.0,
        )
    ledger = SpendLedger(
        Path(settings.spend_ledger_path),
        prices=prices,
        daily_cap_usd=settings.daily_spend_cap_usd,
        balance_floor_usd=settings.spend_floor_usd,
    )
    ledger.require_price(model)
    return OpenAILLM(
        api_key=settings.llm_api_key or settings.openai_api_key or "",
        base_url=settings.llm_base_url or settings.openai_base_url or "https://api.openai.com/v1",
        model=model,
        ledger=ledger,
        timeout_seconds=float(settings.llm_timeout),
        rpm=settings.llm_rpm,
        tpm=settings.llm_tpm,
        max_prompt_tokens=settings.llm_max_prompt_tokens,
    )
