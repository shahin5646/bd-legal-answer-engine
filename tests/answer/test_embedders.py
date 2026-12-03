"""Offline unit tests for EmbedderProtocol implementations and SpendLedger guards."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from legal.answer.embedders import (
    BgeM3Embedder,
    GeminiEmbedder,
    OpenAIEmbedder,
    VoyageEmbedder,
    prepare_embed_text,
)
from legal.core.ledger import ModelPrice, PriceNotConfiguredError, SpendLedger, SpendLimitError


def test_prepare_embed_text_normalizes_nfc_bangla_ya() -> None:
    nfc = prepare_embed_text("বিশ্ববিদ্যাল\u09df")
    nfd = prepare_embed_text("বিশ্ববিদ্যাল\u09af\u09bc")
    assert nfc == nfd


@pytest.mark.parametrize(
    "cls",
    [GeminiEmbedder, OpenAIEmbedder, VoyageEmbedder],
)
def test_paid_embedders_refuse_unpriced_call_before_network(
    cls: type[GeminiEmbedder] | type[OpenAIEmbedder] | type[VoyageEmbedder],
    tmp_path: Path,
) -> None:
    def _must_not_call(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Network called before SpendLedger price check: {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(_must_not_call))
    ledger = SpendLedger(tmp_path / "ledger.jsonl", prices={})
    embedder = cls(api_key="test-key", ledger=ledger, client=client)
    with pytest.raises(PriceNotConfiguredError):
        embedder.embed_query("Section 11 witnesses")


def test_openai_embedder_records_ledger_and_respects_cap(tmp_path: Path) -> None:
    def _ok_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        assert payload["model"] == "text-embedding-3-large"
        return httpx.Response(
            200,
            json={
                "model": "text-embedding-3-large",
                "data": [{"index": 0, "embedding": [0.1, 0.2, 0.3]}],
                "usage": {"prompt_tokens": 1000},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(_ok_handler))
    ledger = SpendLedger(
        tmp_path / "ledger.jsonl",
        prices={"text-embedding-3-large": ModelPrice(input_per_1m=0.13)},
        daily_cap_usd=0.0002,
    )
    embedder = OpenAIEmbedder(api_key="test-key", ledger=ledger, client=client)
    vec = embedder.embed_query("বিশ্ববিদ্যাল\u09af\u09bc")
    assert vec == [0.1, 0.2, 0.3]
    assert ledger.today_spend_usd() > 0.0001
    with pytest.raises(SpendLimitError):
        embedder.embed_query("second query exceeds cap")


def test_bge_m3_raises_clear_error_when_local_package_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    def _fail_import(name: str):
        raise ImportError(name)

    monkeypatch.setattr(importlib, "import_module", _fail_import)
    embedder = BgeM3Embedder()
    with pytest.raises(RuntimeError, match="BGE-M3 requires"):
        embedder.embed_query("test")
