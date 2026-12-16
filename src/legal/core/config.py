"""Core configuration and settings for Research Assistant."""

from __future__ import annotations

import logging

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


class BudgetConfig(BaseModel):
    """Graph-level budget limits enforced by the supervisor."""

    max_sub_questions: int = Field(default=3, description="Hard cap on planned sub-questions.")
    max_searches_per_sub_question: int = Field(
        default=3, description="Hard cap on searches per sub-question."
    )
    max_total_tokens: int = Field(default=50000, description="Max total token ceiling for the run.")
    wall_clock_ceiling_seconds: float = Field(
        default=300.0, description="Maximum wall clock run duration in seconds."
    )
    max_revisions_per_sub_question: int = Field(
        default=1, description="Strict 1-revision limit per sub-question."
    )
    require_human_approval: bool = Field(
        default=False, description="Pause before writer_node for human approval gate."
    )
    parallel_research: bool = Field(
        default=False, description="Execute researcher passes across sub-questions in parallel."
    )


class Settings(BaseSettings):
    """Application-wide settings loaded from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    openai_api_key: str | None = None
    inmetech_api_key: str | None = None
    openai_base_url: str | None = None
    tavily_api_key: str | None = None
    llm_model: str = "gpt-5.4-mini-2026-03-17"
    llm_models: str = ""
    llm_price_input_per_1m: float | None = None
    llm_price_output_per_1m: float | None = None
    llm_rpm: int = 60
    llm_tpm: int = 60000
    llm_max_prompt_tokens: int = 6000
    llm_temperature: float = 0.0
    llm_timeout: int = 60
    redis_url: str = "redis://localhost:6379/0"

    # BD Legal Answer Engine settings
    environment: str = "development"
    allowed_origins: str = "http://localhost:5173"
    demo_invite_tokens: str = ""
    answer_languages: str = "en"
    retrieval_mode: str = "rrf"
    database_url: str = "postgresql://legal:legal@localhost:5432/legal"
    database_url_readonly: str | None = None
    cache_writer_database_url: str | None = None
    db_connect_timeout_seconds: int = 2
    llm_api_key: str = ""
    llm_base_url: str = ""
    embedding_model: str = "text-embedding-3-large"
    openai_embed_price_per_1m: float | None = None
    rerank_api_key: str = ""
    rerank_model: str = ""
    index_version: str = "bakeoff_openai_3_large_v2_nfc"
    crawl_version: str = "crawl_v1"
    spend_ledger_path: str = "logs/embedding_spend_ledger.jsonl"
    crawler_user_agent: str = "BDLegalEngineBot/0.1 (+contact: shahinsmnok99@gmail.com)"
    crawl_delay_seconds: float = 2.2
    crawl_request_timeout_seconds: float = 30.0
    crawl_heartbeat_ttl_seconds: float = 45.0
    crawl_workers: int = 3
    crawl_kill_switch: bool = False
    spend_floor_usd: float = 0.30
    daily_spend_cap_usd: float = 0.05
    query_rewrite_enabled: bool = False
    groq_api_key: str | None = None
    query_rewrite_model: str = "openai/gpt-oss-120b"
    query_rewrite_timeout_s: float = 4.0
    clarify_model: str = "openai/gpt-oss-20b"
    clarify_timeout_s: float = 4.0

    def answer_language_list(self) -> tuple[str, ...]:
        """Return configured answer/retrieval languages (default ('en',))."""
        langs = tuple(x.strip().lower() for x in self.answer_languages.split(",") if x.strip())
        return langs or ("en",)

    def invite_token_set(self) -> set[str]:
        """Return configured invite-only demo bearer tokens (empty = disabled)."""
        return {t.strip() for t in self.demo_invite_tokens.split(",") if t.strip()}

    def answer_database_url(self) -> str:
        """Return DATABASE_URL_READONLY when set, else fall back to DATABASE_URL with a warning."""
        if self.database_url_readonly:
            return self.database_url_readonly
        logger.warning(
            "DATABASE_URL_READONLY is unset; falling back to DATABASE_URL for answer/retrieval path"
        )
        return self.database_url

    def cache_database_url(self) -> str | None:
        """Return CACHE_WRITER_DATABASE_URL when set (privileged only on semantic cache)."""
        return self.cache_writer_database_url or None


settings = Settings()
