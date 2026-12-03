"""Generate an evidence markdown report with 95% Wilson intervals and eval-plan gates (P-E5, P-E7)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT / "src"))

from legal.answer.eval_runner import wilson_interval  # noqa: E402


def _parse_ratio(val: Any) -> tuple[int, int]:
    if isinstance(val, dict) and "exact" in val and "total" in val:
        return int(val["exact"]), int(val["total"])
    if isinstance(val, dict) and "handled" in val and "total" in val:
        return int(val["handled"]), int(val["total"])
    if isinstance(val, str) and "/" in val:
        a, b = val.split("/", 1)
        return int(a), int(b)
    return 0, 0


def format_evidence_markdown(
    records: list[dict[str, Any]],
    *,
    clean_commit: str | None = None,
) -> str:
    """Format eval JSON records into a markdown evidence report with Wilson intervals and gates."""
    lines = [
        "# Evaluation Evidence Report",
        "",
        f"- **Tree status:** {clean_commit or 'working tree (no git commit hash)'}",
        "",
    ]
    for rec in records:
        model = rec.get("model") or rec.get("model_names", {}).get("llm", "unknown")
        rows = rec.get("rows", rec.get("row_count", 0))
        cit_ok, cit_tot = _parse_ratio(rec.get("citation_exactness"))
        cit_rate = (cit_ok / cit_tot) if cit_tot else 0.0
        cit_ci = wilson_interval(cit_ok, cit_tot)
        cit_gate = "PASS" if (cit_tot > 0 and cit_rate >= 0.95) else "FAIL"

        rep_ok, rep_tot = _parse_ratio(rec.get("repeal_handled") or rec.get("repeal_handling"))
        rep_ci = wilson_interval(rep_ok, rep_tot)
        rep_gate = "PASS" if (rep_tot > 0 and (rep_ok / rep_tot) >= (7 / 8)) else "FAIL"

        abs_raw = rec.get("abstain_correct")
        if abs_raw is None and isinstance(rec.get("abstention"), dict):
            abs_ok = int(rec["abstention"].get("abstain_correct", 0))
            abs_tot = int(rec["abstention"].get("abstain_total", 0))
        else:
            abs_ok, abs_tot = _parse_ratio(abs_raw)
        abs_ci = wilson_interval(abs_ok, abs_tot)
        abs_gate = "PASS" if (abs_tot > 0 and (abs_ok / abs_tot) >= (7 / 8)) else "FAIL"

        ref_ok, ref_tot = _parse_ratio(rec.get("refusal_exact") or rec.get("refusal_exactness"))
        ref_ci = wilson_interval(ref_ok, ref_tot)
        ref_gate = "PASS" if (ref_tot > 0 and ref_ok == ref_tot) else "FAIL"

        lines.extend(
            [
                f"## Model: `{model}` (`n={rows}`)",
                "",
                "| Gate | Threshold | Measured | 95% Wilson CI | Status |",
                "|---|---|---|---|---|",
                f"| Citation exactness | >= 0.95 | {cit_ok}/{cit_tot} ({cit_rate:.4f}) | [{cit_ci[0]:.4f}, {cit_ci[1]:.4f}] | **{cit_gate}** |",
                f"| Repeal traps handled | >= 7/8 (0.875) | {rep_ok}/{rep_tot} | [{rep_ci[0]:.4f}, {rep_ci[1]:.4f}] | **{rep_gate}** |",
                f"| Abstain rows abstained | >= 7/8 (0.875) | {abs_ok}/{abs_tot} | [{abs_ci[0]:.4f}, {abs_ci[1]:.4f}] | **{abs_gate}** |",
                f"| Refusal exactness | 1.00 | {ref_ok}/{ref_tot} | [{ref_ci[0]:.4f}, {ref_ci[1]:.4f}] | **{ref_gate}** |",
                "| Human faithfulness (20-row sample) | >= 0.90 | Not yet measured | — | **NOT_MEASURED** |",
                "",
            ]
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate eval evidence report with Wilson CIs.")
    parser.add_argument("--input", type=Path, required=True, help="JSON output from eval_llm_dev.py or eval_runner.py")
    parser.add_argument("--out", type=Path, default=_ROOT / "docs" / "evidence" / "latest_eval_report.md")
    parser.add_argument("--commit", type=str, default=None)
    args = parser.parse_args()

    raw = json.loads(args.input.read_text(encoding="utf-8"))
    records = raw if isinstance(raw, list) else [raw]
    md = format_evidence_markdown(records, clean_commit=args.commit)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(md, encoding="utf-8")
    print(f"Wrote evidence report to {args.out}")


if __name__ == "__main__":
    main()
