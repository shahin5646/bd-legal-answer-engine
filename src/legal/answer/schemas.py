"""Strict Pydantic schemas for the answer path (fail fast on malformed payloads)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class HistoryTurn(BaseModel):
    """Single prior conversation turn for follow-up rewriting."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class ClarificationAnswer(BaseModel):
    """Single HITL clarification question-answer pair."""

    model_config = ConfigDict(extra="forbid")

    q: str = Field(min_length=1, max_length=500)
    a: str = Field(default="", max_length=500)


class AskRequest(BaseModel):
    """POST /api/ask request body."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=1000)
    history: list[HistoryTurn] = Field(default_factory=list, max_length=3)
    allow_repealed: bool = False
    repealed_mode: Literal["auto", "always"] = "auto"
    clarifications: list[ClarificationAnswer] = Field(default_factory=list, max_length=2)

    @field_validator("question")
    @classmethod
    def _strip_non_empty(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("question must not be blank")
        return cleaned


class QueryTarget(BaseModel):
    """Named Act/section target extracted by the query planner."""

    model_config = ConfigDict(extra="forbid")

    act_name: str | None = None
    year: int | None = None
    section_number: str | None = None


class QueryPlan(BaseModel):
    """Structured planner output."""

    model_config = ConfigDict(extra="forbid")

    standalone_query: str = Field(min_length=1)
    targets: list[QueryTarget] = Field(default_factory=list)
    ask_about_repeal: bool = False
    language: Literal["en", "bn"] = "en"


class AnswerSentence(BaseModel):
    """Single generated sentence with mandatory cited chunk IDs."""

    model_config = ConfigDict(extra="forbid")

    sentence_text: str = Field(min_length=1)
    cited_chunk_ids: list[str] = Field(default_factory=list)


class AnswerPayload(BaseModel):
    """Structured LLM answer payload."""

    model_config = ConfigDict(extra="forbid")

    sentences: list[AnswerSentence] = Field(default_factory=list)
    abstained: bool = False


class CitationMetadata(BaseModel):
    """Citation metadata built strictly from Postgres chunk/section/act rows."""

    model_config = ConfigDict(extra="forbid")

    chunk_id: str
    act_id: int
    act_title: str
    act_no: str | None = None
    year: int | None = None
    section_number: str
    section_heading: str | None = None
    section_text: str | None = None
    amendment_notes: str | None = None
    source_url: str
    crawled_at: datetime
    status: str
    status_evidence: str | None = None
    repealed_by: str | None = None
    repealed_by_kind: str | None = None
    repealing_instrument_identified: bool = True


class RetrievedChunk(BaseModel):
    """Retrieved statute chunk with its authoritative metadata."""

    model_config = ConfigDict(extra="forbid")

    chunk_id: str
    section_id: int
    act_id: int
    text: str
    score: float
    dense_score: float | None = None
    fts_score: float | None = None
    metadata: CitationMetadata


class FeedbackRequest(BaseModel):
    """POST /api/feedback request body."""

    model_config = ConfigDict(extra="forbid")

    answer_id: int = Field(ge=1)
    rating: Literal[-1, 1]


class ContextPreviewRequest(BaseModel):
    """POST /api/context/preview request body."""

    model_config = ConfigDict(extra="forbid")

    draft: str = ""
    history: list[HistoryTurn] = Field(default_factory=list, max_length=3)
    history_ids: list[int] = Field(default_factory=list)
    allow_repealed: bool = False


class ContextPreviewResponse(BaseModel):
    """Deterministic context and repeal preview matching /api/ask."""

    model_config = ConfigDict(extra="forbid")

    turns_used: int
    turns_cap: int = 3
    carries_context: bool
    reason: str
    detected_act_ids: list[int] = Field(default_factory=list)
    include_repealed: bool = False
    repeal_reason: str | None = None


class ClarifyRequest(BaseModel):
    """POST /api/clarify request body."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=1000)


class ClarifyQuestion(BaseModel):
    """Single HITL clarifying question."""

    model_config = ConfigDict(extra="forbid")

    id: str
    question: str
    choices: list[str] = Field(default_factory=list)


class ClarifyResponse(BaseModel):
    """POST /api/clarify response."""

    model_config = ConfigDict(extra="forbid")

    questions: list[ClarifyQuestion] = Field(default_factory=list)
    boundary_notice: str | None = None
