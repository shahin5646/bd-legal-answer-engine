"""Verify evals/golden_en.yaml rows against local Postgres acts/sections (offline).

Usage:
    uv run python scripts/check_golden.py
"""

from __future__ import annotations

import copy
import re
import sys
from pathlib import Path
from typing import Any

import psycopg
import yaml

_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root / "src"))

from legal.core.config import Settings  # noqa: E402
from legal.parse.bdlaws import normalize_unicode_nfc  # noqa: E402


def _norm(text: str) -> str:
    return normalize_unicode_nfc(" ".join(text.split()))


def _is_full_clause_match(norm_quote: str, norm_body: str) -> tuple[bool, str | None]:
    idx = norm_body.find(norm_quote)
    if idx == -1:
        return False, "not_found_verbatim"
    end_idx = idx + len(norm_quote)
    if end_idx < len(norm_body) and (norm_body[end_idx].isalnum() or norm_body[end_idx] == "_"):
        return False, f"mid_token_cutoff_before_{norm_body[end_idx]!r}"
    if idx > 0 and (norm_body[idx - 1].isalnum() or norm_body[idx - 1] == "_"):
        return False, f"mid_token_start_after_{norm_body[idx - 1]!r}"
    words = re.findall(r"\w+", norm_quote)
    if len(words) < 4 and not norm_quote.endswith((".", ";", "।")):
        return False, f"too_short_not_a_full_clause ({len(words)} words)"
    return True, None


def check_rows(rows: list[dict[str, Any]], cur: psycopg.Cursor) -> tuple[int, list[str]]:
    """Return (passed_count, error_messages) for all rows."""
    passed = 0
    errors: list[str] = []

    for row in rows:
        qid = row["id"]
        golds = row.get("gold_sections") or []
        row_ok = True
        for gold in golds:
            act_id = gold["act_id"]
            sec_num = str(gold["section"])
            quote = gold.get("exact_quote", "")
            cur.execute(
                """
                SELECT a.id, s.body
                FROM sections s
                JOIN acts a ON a.id = s.act_id
                WHERE a.id = %s AND s.number = %s
                """,
                (act_id, sec_num),
            )
            db_rows = cur.fetchall()
            if not db_rows:
                errors.append(f"{qid}: act_id={act_id} section={sec_num!r} not found in DB")
                row_ok = False
                continue
            norm_quote = _norm(quote)
            matched = False
            last_reason = "not_found_verbatim"
            for _, body in db_rows:
                ok, reason = _is_full_clause_match(norm_quote, _norm(body))
                if ok:
                    matched = True
                    break
                if reason:
                    last_reason = reason
            if not matched:
                errors.append(
                    f"{qid}: quote {quote!r} failed ({last_reason}) in act_id={act_id} sec={sec_num!r}"
                )
                row_ok = False
        if row_ok:
            passed += 1

    return passed, errors


_SEC_IN_Q_RE = re.compile(r"\bsections?\s+([0-9]+[A-Za-z]*)\b", re.IGNORECASE)


def audit_section_labels(rows: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """Return (audit_errors, rows_without_section_in_question) for rows with gold_sections."""
    errors: list[str] = []
    no_section_rows: list[str] = []
    for row in rows:
        gold = row.get("gold_sections") or []
        if not gold:
            continue
        named_secs = [s.lower() for s in _SEC_IN_Q_RE.findall(str(row.get("question", "")))]
        if not named_secs:
            no_section_rows.append(f"{row['id']}({row.get('split')},{row.get('category')})")
            continue
        gold_secs = {str(g.get("section", "")).strip().lower() for g in gold}
        for sec in named_secs:
            if sec not in gold_secs:
                errors.append(
                    f"{row['id']}: question names section '{sec}' but gold_sections has {sorted(gold_secs)}"
                )
    return errors, no_section_rows


def main() -> int:
    golden_path = _root / "evals" / "golden_en.yaml"
    doc = yaml.safe_load(golden_path.read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = doc["rows"]

    env_file = _root / ".env"
    settings = Settings(_env_file=env_file) if env_file.exists() else Settings()

    with psycopg.connect(settings.database_url, connect_timeout=3) as conn:
        with conn.cursor() as cur:
            passed, errors = check_rows(rows, cur)
            print(f"check_golden: {passed} of {len(rows)} rows passed")
            for err in errors:
                print(f"  ERROR: {err}")

            audit_errors, no_sec_rows = audit_section_labels(rows)
            print(f"label_audit: errors={len(audit_errors)}")
            for err in audit_errors:
                print(f"  AUDIT_ERROR: {err}")
            print(f"rows_without_section_in_question ({len(no_sec_rows)}): {no_sec_rows}")

            bad_section = copy.deepcopy(rows[0])
            bad_section["question"] = "What is under section 11?"
            bad_section["gold_sections"][0]["section"] = "1"
            sec_audit_errors, _ = audit_section_labels([bad_section])
            print(
                f"negative_control_section_mismatch: errors={len(sec_audit_errors)} "
                f"({sec_audit_errors[0] if sec_audit_errors else 'none'})"
            )

            # Negative control 1: altered quote
            sample_row = next(copy.deepcopy(r) for r in rows if r.get("gold_sections"))
            sample_row["gold_sections"][0]["exact_quote"] = "ALTERED NONEXISTENT QUOTE XYZ"
            nc_passed, nc_errors = check_rows([sample_row], cur)
            print(
                f"negative_control_altered: passed={nc_passed}/1 errors={len(nc_errors)} "
                f"({nc_errors[0] if nc_errors else 'none'})"
            )

            # Negative control 2: mid-word cut quote
            midword_row = next(copy.deepcopy(r) for r in rows if r.get("gold_sections"))
            midword_row["gold_sections"][0]["exact_quote"] = "three witnes"
            mw_passed, mw_errors = check_rows([midword_row], cur)
            print(
                f"negative_control_midword: passed={mw_passed}/1 errors={len(mw_errors)} "
                f"({mw_errors[0] if mw_errors else 'none'})"
            )
            if (
                errors
                or audit_errors
                or nc_passed != 0
                or mw_passed != 0
                or not sec_audit_errors
            ):
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
