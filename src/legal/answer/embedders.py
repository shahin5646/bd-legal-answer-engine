"""EmbedderProtocol implementations for local BGE-M3 and paid API candidates (D4/D19)."""

from __future__ import annotations

import importlib
import time
from collections.abc import Sequence
from typing import Any

import httpx

from legal.core.ledger import SpendLedger, verify_model_identity
from legal.index.chunker import DOCUMENT_RECIPE_VERSION
from legal.parse.bdlaws import normalize_unicode_nfc

EMBEDDING_RECIPE = f"{DOCUMENT_RECIPE_VERSION}:nfc_raw"


def prepare_embed_text(text: str) -> str:
    """Shared document and query normalization recipe (Rule 9, D19)."""
    return normalize_unicode_nfc(text)


def _estimate_tokens(texts: Sequence[str]) -> int:
    return sum(max(1, len(t) // 4) for t in texts)


class BgeM3Embedder:
    """Local BAAI/bge-m3 embedder via FlagEmbedding or sentence-transformers."""

    model = "BAAI/bge-m3"
    dim = 1024

    def __init__(self, *, model_name: str = "BAAI/bge-m3") -> None:
        self.model = model_name
        self._backend: Any = None

    def _load(self) -> Any:
        if self._backend is not None:
            return self._backend
        try:
            st = importlib.import_module("sentence_transformers")
            self._backend = ("st", st.SentenceTransformer(self.model))
            return self._backend
        except ImportError:
            pass
        try:
            fe = importlib.import_module("FlagEmbedding")
            self._backend = ("flag", fe.BGEM3FlagModel(self.model, use_fp16=True))
            return self._backend
        except ImportError as exc:
            raise RuntimeError(
                "BGE-M3 requires 'sentence-transformers' or 'FlagEmbedding' to be installed."
            ) from exc

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        normed = [prepare_embed_text(t) for t in texts]
        kind, model = self._load()
        if kind == "st":
            vecs = model.encode(normed, normalize_embeddings=True)
            return [list(map(float, v)) for v in vecs]
        out = model.encode(normed)["dense_vecs"]
        return [list(map(float, v)) for v in out]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


class _SpendGuardedEmbedder:
    """Base helper enforcing SpendLedger budget & pricing before any paid API call."""

    model: str
    dim: int

    def __init__(
        self,
        *,
        api_key: str,
        ledger: SpendLedger,
        client: httpx.Client | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        self._api_key = api_key
        self._ledger = ledger
        self._client = client
        self._timeout = timeout_seconds

    def _check_budget(self, normed_texts: Sequence[str]) -> int:
        est_tokens = _estimate_tokens(normed_texts)
        price = self._ledger.require_price(self.model)
        est_cost = (est_tokens / 1_000_000.0) * price.input_per_1m
        self._ledger.check_budget(self.model, est_cost)
        return est_tokens

    def _post_json(self, url: str, *, json_body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        for attempt in range(3):
            if self._client is not None:
                resp = self._client.post(url, json=json_body, headers=headers, timeout=self._timeout)
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    resp = client.post(url, json=json_body, headers=headers)
            if resp.status_code in {502, 503, 504} and attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                continue
            resp.raise_for_status()
            return resp.json()
        resp.raise_for_status()
        return resp.json()

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        raise NotImplementedError


class GeminiEmbedder(_SpendGuardedEmbedder):
    """Google Gemini embedding client (gemini-embedding-001) with SpendLedger guard."""

    model = "gemini-embedding-001"
    dim = 3072

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        normed = [prepare_embed_text(t) for t in texts]
        est_tokens = self._check_budget(normed)
        if not self._api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured.")
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:batchEmbedContents"
            f"?key={self._api_key}"
        )
        requests = [
            {"model": f"models/{self.model}", "content": {"parts": [{"text": t}]}}
            for t in normed
        ]
        data = self._post_json(
            url,
            json_body={"requests": requests},
            headers={"Content-Type": "application/json"},
        )
        self._ledger.record(
            model=self.model,
            purpose="embedding",
            input_tokens=est_tokens,
            output_tokens=0,
        )
        return [list(map(float, item["values"])) for item in data["embeddings"]]


class OpenAIEmbedder(_SpendGuardedEmbedder):
    """OpenAI embedding client (text-embedding-3-large) with SpendLedger guard."""

    model = "text-embedding-3-large"
    dim = 3072

    def __init__(
        self,
        *,
        api_key: str,
        ledger: SpendLedger,
        base_url: str = "https://api.openai.com/v1",
        client: httpx.Client | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        super().__init__(api_key=api_key, ledger=ledger, client=client, timeout_seconds=timeout_seconds)
        self._base_url = base_url.rstrip("/")

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        normed = [prepare_embed_text(t) for t in texts]
        est_tokens = self._check_budget(normed)
        if not self._api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured.")
        data = self._post_json(
            f"{self._base_url}/embeddings",
            json_body={"model": self.model, "input": normed},
            headers={"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"},
        )
        verify_model_identity(self.model, str(data.get("model", "")))
        usage_tokens = int(data.get("usage", {}).get("prompt_tokens", est_tokens))
        self._ledger.record(
            model=self.model,
            purpose="embedding",
            input_tokens=usage_tokens,
            output_tokens=0,
        )
        items = sorted(data["data"], key=lambda d: int(d["index"]))
        return [list(map(float, item["embedding"])) for item in items]


class VoyageEmbedder(_SpendGuardedEmbedder):
    """Voyage AI embedding client (voyage-4) with SpendLedger guard."""

    model = "voyage-4"
    dim = 1024

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        normed = [prepare_embed_text(t) for t in texts]
        est_tokens = self._check_budget(normed)
        if not self._api_key:
            raise RuntimeError("VOYAGE_API_KEY is not configured.")
        data = self._post_json(
            "https://api.voyageai.com/v1/embeddings",
            json_body={"model": self.model, "input": normed},
            headers={"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"},
        )
        verify_model_identity(self.model, str(data.get("model", "")))
        usage_tokens = int(data.get("usage", {}).get("total_tokens", est_tokens))
        self._ledger.record(
            model=self.model,
            purpose="embedding",
            input_tokens=usage_tokens,
            output_tokens=0,
        )
        items = sorted(data["data"], key=lambda d: int(d["index"]))
        return [list(map(float, item["embedding"])) for item in items]
