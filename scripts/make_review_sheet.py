"""Generate evals/review_en.md for owner review of golden_en.yaml (offline, no retrieval).

Usage:
    uv run --offline python scripts/make_review_sheet.py
"""

from __future__ import annotations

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


def _highlight_quote(section_text: str, quote: str) -> str:
    """Return NFC-normalized single-paragraph section text with quote bolded."""
    norm_body = normalize_unicode_nfc(" ".join(section_text.split()))
    norm_quote = normalize_unicode_nfc(" ".join(quote.split()))
    if not norm_quote:
        return norm_body
    idx = norm_body.find(norm_quote)
    if idx != -1:
        end = idx + len(norm_quote)
        return f"{norm_body[:idx]}**{norm_body[idx:end]}**{norm_body[end:]}"
    pattern = re.escape(norm_quote)
    return re.sub(pattern, lambda m: f"**{m.group(0)}**", norm_body, count=1)


def build_review_markdown(
    golden_path: Path = _root / "evals" / "golden_en.yaml",
    database_url: str | None = None,
) -> str:
    """Build markdown review sheet with heldout rows first (20), then dev (30)."""
    data = yaml.safe_load(golden_path.read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = data.get("rows", [])
    heldout = [r for r in rows if r.get("split") == "heldout"]
    dev = [r for r in rows if r.get("split") == "dev"]
    ordered = heldout + dev

    env_path = _root / ".env"
    cfg = Settings(_env_file=env_path) if env_path.exists() else Settings()
    dsn = database_url or cfg.database_url

    lines: list[str] = [
        "# English Golden Set Review Sheet (Generated — Do Not Hand-Edit)",
        "",
        f"- **Source:** `{golden_path.relative_to(_root).as_posix()}` (`status: {data.get('status')}`, `corpus_version: {data.get('corpus_version')}`)",
        f"- **Order:** `heldout` ({len(heldout)} rows) first, then `dev` ({len(dev)} rows); total {len(ordered)} rows.",
        "- **Instructions:** Mark `Owner verdict:` as `ok`, `fix`, or `reject`.",
        "",
    ]

    with psycopg.connect(dsn, connect_timeout=3) as conn:
        with conn.cursor() as cur:
            for row in ordered:
                rid = row["id"]
                split = row["split"]
                cat = row["category"]
                question = " ".join(str(row["question"]).split())
                expected_answer = " ".join(str(row.get("expected_answer", "")).split())
                gold_sections: list[dict[str, Any]] = row.get("gold_sections") or []

                lines.append(f"### {rid} | `{split}` | `{cat}`")
                lines.append(f"**Q:** {question}")
                lines.append(f"**Expected:** {expected_answer}")

                if not gold_sections:
                    lines.append(f"**Cited:** None (`{row.get('expected_behavior', 'abstain')}`)")
                    lines.append("**Source (NFC):** N/A")
                else:
                    for gs in gold_sections:
                        act_id = int(gs["act_id"])
                        sec_no = str(gs["section"])
                        quote = str(gs.get("exact_quote", ""))
                        cur.execute("SELECT title FROM acts WHERE id = %s", (act_id,))
                        act_row = cur.fetchone()
                        act_title = (
                            normalize_unicode_nfc(act_row[0]) if act_row else str(gs.get("act", ""))
                        )
                        cur.execute(
                            "SELECT body FROM sections WHERE act_id = %s AND number = %s LIMIT 1",
                            (act_id, sec_no),
                        )
                        sec_row = cur.fetchone()
                        sec_body = sec_row[0] if sec_row else ""
                        highlighted = _highlight_quote(sec_body, quote)
                        lines.append(f"**Cited:** {act_title} (`act_id={act_id}`, Section `{sec_no}`)")
                        lines.append(f"**Source (NFC):** {highlighted}")

                lines.append("")
                lines.append("Owner verdict: ok | fix | reject")
                lines.append("")

    return "\n".join(lines)


def main() -> int:
    out_path = _root / "evals" / "review_en.md"
    content = build_review_markdown()
    out_path.write_text(content, encoding="utf-8")
    print(f"Wrote {out_path.relative_to(_root).as_posix()} ({len(content.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
