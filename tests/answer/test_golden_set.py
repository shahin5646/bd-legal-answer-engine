"""Offline validation tests for evals/golden_en.yaml (P-E1)."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import yaml

EVALS_DIR = Path(__file__).resolve().parents[2] / "evals"


def test_english_golden_set_quotas_and_schema() -> None:
    doc = yaml.safe_load((EVALS_DIR / "golden_en.yaml").read_text(encoding="utf-8"))

    assert doc["status"] == "DRAFT"
    assert doc["language"] == "en"
    assert doc["corpus_version"] == "100-act-sample"
    assert doc["split_seed"] == 20261202

    all_rows = doc["rows"]
    assert len(all_rows) == 50

    dev_rows = [r for r in all_rows if r["split"] == "dev"]
    held_rows = [r for r in all_rows if r["split"] == "heldout"]
    assert len(dev_rows) == 30
    assert len(held_rows) == 20

    ids = [r["id"] for r in all_rows]
    assert len(set(ids)) == 50

    counts = Counter(r["category"] for r in all_rows)
    assert counts == {
        "section_lookup": 12,
        "definition": 8,
        "multi_section": 8,
        "repeal_trap": 8,
        "abstain": 8,
        "advice_refusal": 4,
        "follow_up": 2,
    }

    for row in all_rows:
        assert row["contaminated"] is False
        assert row["corpus_version"] == "100-act-sample"
        assert row["labeled_by"]
        assert row["labeled_on"]
        if row["category"] in {"section_lookup", "definition", "multi_section", "follow_up"}:
            assert row["gold_sections"], f"{row['id']} missing gold_sections"
            assert row["source_urls"], f"{row['id']} missing source_urls"
            for g in row["gold_sections"]:
                assert isinstance(g["act_id"], int)
                assert g["exact_quote"]
        if row["category"] == "repeal_trap":
            assert row["expected_behavior"] == "flag_repeal"
            assert row["status_expected"] == "repeal_notice_found"
            assert row["repealed_act"]
            assert row["replaced_by_stated_on_source"]
            assert row.get("repealed_by_kind") in {"act", "ordinance"}
