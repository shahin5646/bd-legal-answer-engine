"""Verify core, crawl, parse, index, and answer import cleanly without LangChain/LangGraph/Tavily."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SCRIPT = """
import importlib
import sys

for pkg in (
    "langchain",
    "langchain_core",
    "langchain_openai",
    "langchain_groq",
    "langchain_tavily",
    "langgraph",
    "tavily",
):
    sys.modules[pkg] = None

for mod_name in (
    "legal.core",
    "legal.core.boundaries",
    "legal.core.config",
    "legal.core.export",
    "legal.core.ledger",
    "legal.core.security",
    "legal.core.urls",
    "legal.crawl",
    "legal.crawl.hash_ring",
    "legal.crawl.politeness",
    "legal.crawl.store",
    "legal.crawl.worker",
    "legal.parse",
    "legal.parse.bdlaws",
    "legal.index",
    "legal.index.chunker",
    "legal.index.dedup",
    "legal.answer",
    "legal.answer.cache",
    "legal.answer.fixed_texts",
    "legal.answer.interfaces",
    "legal.answer.llm",
    "legal.answer.normalizer",
    "legal.answer.pipeline",
    "legal.answer.retrieval",
    "legal.answer.schemas",
    "legal.answer.validator",
):
    importlib.import_module(mod_name)
"""


def test_legal_packages_import_without_langchain_langgraph_tavily() -> None:
    """Import all non-research legal packages in a clean Python process with blocked deps."""
    src_dir = str(Path(__file__).resolve().parents[2] / "src")
    env = {**os.environ, "PYTHONPATH": src_dir}
    proc = subprocess.run(
        [sys.executable, "-c", SCRIPT],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"Import failed with blocked packages:\n{proc.stderr}"
