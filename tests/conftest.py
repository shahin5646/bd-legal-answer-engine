"""Shared test fixtures — mock LLM, sample legal analysts, etc."""

import socket
import sys
from dataclasses import dataclass
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage

_ALLOWED_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "::ffff:127.0.0.1", "0.0.0.0", ""}


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip requires_llm tests by default unless -m requires_llm is explicitly requested."""
    markexpr = config.getoption("-m") or ""
    if "requires_llm" in markexpr:
        return
    skip_llm = pytest.mark.skip(
        reason="requires_llm tests are skipped by default; pass -m requires_llm to run"
    )
    for item in items:
        if item.get_closest_marker("requires_llm") is not None:
            item.add_marker(skip_llm)


@pytest.fixture(autouse=True)
def _isolate_offline_tests(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """Prevent non-requires_llm tests from using live LLM/search/LangSmith keys from .env."""
    if request.node.get_closest_marker("requires_llm") is not None:
        return
    for var in (
        "OPENAI_API_KEY",
        "INMETECH_API_KEY",
        "GROQ_API_KEY",
        "LLM_API_KEY",
        "GROQ_API_KEY",
        "OPENROUTER_API_KEY",
        "PLANNER_API_KEY",
        "RESEARCHER_API_KEY",
        "WRITER_API_KEY",
        "GENERAL_API_KEY",
        "LLM_PROVIDER",
        "OPENAI_BASE_URL",
        "TAVILY_API_KEY",
        "LANGCHAIN_API_KEY",
        "LANGSMITH_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)

    try:
        from legal.research import llm as research_llm

        def _offline_get_llm(*args, **kwargs):
            raise ConnectionError("Offline test mode: live LLM disabled")

        monkeypatch.setattr(research_llm, "llm", None)
        monkeypatch.setattr(research_llm, "get_llm", _offline_get_llm)
    except ImportError:
        pass

    try:
        from legal.answer import pipeline as answer_pipeline
        from legal.api import app as api_app

        orig_build_pipeline = answer_pipeline.build_answer_pipeline

        def _offline_build_answer_pipeline(*args, **kwargs):
            kwargs["enable_cache"] = False
            return orig_build_pipeline(*args, **kwargs)

        monkeypatch.setattr(answer_pipeline, "build_answer_pipeline", _offline_build_answer_pipeline)
        monkeypatch.setattr(api_app, "build_answer_pipeline", _offline_build_answer_pipeline)
    except ImportError:
        pass

    try:
        import httpx
        from legal.research.schemas.research import SearchStatus
        from legal.research.tools import page_extractor, search

        orig_fetch = page_extractor.fetch_page_content

        def _offline_fetch_page_content(url: str, timeout: float = 6.0, client=None):
            if client is None or (
                isinstance(client, httpx.Client)
                and not isinstance(
                    getattr(client, "_transport", None),
                    (httpx.MockTransport, httpx.ASGITransport),
                )
            ):
                return "", SearchStatus.FETCH_FAILED
            return orig_fetch(url, timeout=timeout, client=client)

        monkeypatch.setattr(page_extractor, "fetch_page_content", _offline_fetch_page_content)
        monkeypatch.setattr(search, "fetch_page_content", _offline_fetch_page_content)
    except ImportError:
        pass


@pytest.fixture(autouse=True)
def _block_outbound_sockets(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """Block non-local outbound socket connections unless test is marked requires_llm or integration."""
    if (
        request.node.get_closest_marker("requires_llm") is not None
        or request.node.get_closest_marker("integration") is not None
    ):
        return

    orig_connect = socket.socket.connect
    orig_connect_ex = socket.socket.connect_ex
    orig_getaddrinfo = socket.getaddrinfo

    def _guard_host(host: object) -> None:
        if host is None:
            return
        host_str = str(host).lower()
        if host_str not in _ALLOWED_LOCAL_HOSTS:
            raise RuntimeError(f"Offline test guard blocked outbound connection to {host!r}")

    def _guard_address(address: object) -> None:
        if isinstance(address, tuple) and len(address) >= 1:
            _guard_host(address[0])

    def _guarded_connect(self: socket.socket, address: object) -> None:
        _guard_address(address)
        return orig_connect(self, address)  # type: ignore[arg-type]

    def _guarded_connect_ex(self: socket.socket, address: object) -> int:
        _guard_address(address)
        return orig_connect_ex(self, address)  # type: ignore[arg-type]

    def _guarded_getaddrinfo(host: object, *args: object, **kwargs: object) -> object:
        _guard_host(host)
        return orig_getaddrinfo(host, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _guarded_connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", _guarded_getaddrinfo)


@pytest.fixture
def isolated_test_db():
    """Create a fresh temporary Postgres database (legal_test) with migrations, then drop it."""
    import os
    import subprocess
    from pathlib import Path

    import psycopg

    from legal.core.config import Settings

    env_path = Path(__file__).resolve().parents[1] / ".env"
    cfg = Settings(_env_file=env_path) if env_path.exists() else Settings()
    base_url = cfg.database_url.rsplit("/", 1)[0]
    admin_url = f"{base_url}/postgres"
    test_url = f"{base_url}/legal_test"

    try:
        with psycopg.connect(admin_url, autocommit=True, connect_timeout=2) as conn:
            conn.execute("DROP DATABASE IF EXISTS legal_test WITH (FORCE)")
            conn.execute("CREATE DATABASE legal_test")
    except Exception as exc:
        pytest.skip(f"Docker Postgres unavailable: {exc}")

    env = os.environ.copy()
    env["DATABASE_URL"] = test_url
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        yield test_url
    finally:
        try:
            with psycopg.connect(admin_url, autocommit=True, connect_timeout=2) as conn:
                conn.execute("DROP DATABASE IF EXISTS legal_test WITH (FORCE)")
        except Exception:
            pass


@dataclass
class Analyst:
    affiliation: str
    name: str
    role: str
    description: str
    legal_domain: str = ""


@pytest.fixture
def sample_analyst():
    """A reusable BD legal analyst fixture."""
    return Analyst(
        affiliation="Bangladesh Supreme Court Bar Association",
        name="Adv. Fatima Rahman",
        role="Corporate Law Specialist",
        description="Focuses on company formation, foreign investment, and BIDA regulations under the Companies Act 1994.",
        legal_domain="Corporate",
    )


@pytest.fixture
def sample_analysts(sample_analyst):
    """List of legal analysts for graph-level tests."""
    return [
        sample_analyst,
        Analyst(
            affiliation="Dhaka District Bar Association",
            name="Adv. Kamal Hossain",
            role="Criminal Law Analyst",
            description="Focuses on the Penal Code 1860, CrPC 1898, and anti-corruption laws.",
            legal_domain="Criminal",
        ),
    ]


@pytest.fixture
def mock_llm_response():
    """A basic AIMessage mock."""
    return AIMessage(content="This is a mock LLM response.", name="expert")


@pytest.fixture
def mock_llm(mock_llm_response):
    """Patch the LLM to return a deterministic response."""
    mock = MagicMock()
    mock.invoke.return_value = mock_llm_response
    mock.with_structured_output.return_value = mock
    return mock
