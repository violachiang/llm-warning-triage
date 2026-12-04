#!/usr/bin/env python3
"""Generate a markdown report from manually verified triage results.

Usage:
    python scripts/report.py [--input verification.csv] [--output report.md]

The script refuses to generate a report if any true_verdict cell is empty.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

VALID_TRUE_VERDICTS = {"true_positive", "false_positive"}
VALID_LLM_VERDICTS = {"true_positive", "false_positive", "uncertain", None, ""}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate report from verified triage CSV.")
    parser.add_argument("--input", default="verification.csv", help="Verified CSV path.")
    parser.add_argument("--output", default="report.md", help="Output markdown report path.")
    parser.add_argument(
        "--project",
        default="<PROJECT_NAME / COMMIT_SHA>",
        help="Project name or commit analyzed (placeholder by default).",
    )
    return parser.parse_args()


def normalize_verdict(value: object) -> str:
    """Normalize verdict values from CSV; empty/NaN becomes empty string."""
    if value is None:
        return ""
    if isinstance(value, float) and pd.isna(value):
        return ""
    text = str(value).strip()
    return text


def compute_metrics(df: pd.DataFrame) -> dict[str, object]:
    """Compute report metrics from verified data."""
    total = len(df)
    llm_counts = df["llm_verdict_norm"].value_counts(dropna=False).to_dict()
    true_counts = df["true_verdict_norm"].value_counts(dropna=False).to_dict()

    # Accuracy excluding uncertain LLM verdicts.
    non_uncertain = df[df["llm_verdict_norm"].isin({"true_positive", "false_positive"})].copy()
    non_uncertain_total = len(non_uncertain)
    non_uncertain_correct = int(
        (non_uncertain["llm_verdict_norm"] == non_uncertain["true_verdict_norm"]).sum()
    )
    acc_excl_uncertain = (
        (non_uncertain_correct / non_uncertain_total * 100.0) if non_uncertain_total else None
    )

    # Accuracy counting uncertain as incorrect when true verdict is definitive.
    definitive = df[df["true_verdict_norm"].isin(VALID_TRUE_VERDICTS)].copy()
    definitive_total = len(definitive)
    definitive_correct = int((definitive["llm_verdict_norm"] == definitive["true_verdict_norm"]).sum())
    acc_count_uncertain = (
        (definitive_correct / definitive_total * 100.0) if definitive_total else None
    )

    llm_false_positives = int(
        ((df["llm_verdict_norm"] == "true_positive") & (df["true_verdict_norm"] == "false_positive")).sum()
    )
    llm_false_negatives = int(
        ((df["llm_verdict_norm"] == "false_positive") & (df["true_verdict_norm"] == "true_positive")).sum()
    )

    mismatches = df[df["llm_verdict_norm"] != df["true_verdict_norm"]].copy()

    return {
        "total": total,
        "llm_counts": llm_counts,
        "true_counts": true_counts,
        "non_uncertain_total": non_uncertain_total,
        "non_uncertain_correct": non_uncertain_correct,
        "acc_excl_uncertain": acc_excl_uncertain,
        "definitive_total": definitive_total,
        "definitive_correct": definitive_correct,
        "acc_count_uncertain": acc_count_uncertain,
        "llm_false_positives": llm_false_positives,
        "llm_false_negatives": llm_false_negatives,
        "mismatches": mismatches,
    }


def fmt_pct(value: float | None) -> str:
    if value is None:
        return "N/A (no rows)"
    return f"{value:.2f}%"


def fmt_count(counts: dict[object, int], key: str) -> int:
    return int(counts.get(key, 0))


def render_mismatch_table(df: pd.DataFrame) -> str:
    if df.empty:
        return "_No mismatches._\n"

    lines = [
        "| file | line | check_id | LLM verdict | True verdict | Notes |",
        "|---|---:|---|---|---|---|",
    ]
    for _, row in df.iterrows():
        notes = str(row.get("notes", "")).replace("\n", " ").strip()
        if not notes:
            notes = "(fill in short explanation)"
        lines.append(
            "| {file} | {line} | {check_id} | {llm} | {true} | {notes} |".format(
                file=str(row.get("file", "")).replace("|", "\\|"),
                line=row.get("line", ""),
                check_id=str(row.get("check_id", "")).replace("|", "\\|"),
                llm=str(row.get("llm_verdict_norm", "")).replace("|", "\\|"),
                true=str(row.get("true_verdict_norm", "")).replace("|", "\\|"),
                notes=notes.replace("|", "\\|"),
            )
        )
    return "\n".join(lines) + "\n"


def build_report(project: str, metrics: dict[str, object]) -> str:
    llm_counts = metrics["llm_counts"]
    true_counts = metrics["true_counts"]
    mismatches = metrics["mismatches"]
    assert isinstance(llm_counts, dict)
    assert isinstance(true_counts, dict)
    assert isinstance(mismatches, pd.DataFrame)

    report = f"""# LLM-Assisted Static Analyzer Warning Triage Report

## Project / Commit Analyzed
- {project}

## Method
I ran cppcheck on a small open-source C project and collected static-analysis warnings. For each warning, I extracted nearby source code context and asked an LLM to classify the warning as `true_positive`, `false_positive`, or `uncertain`, along with a root cause, fix suggestion, and confidence score. I then manually reviewed the LLM classifications and compared them against my own labels. This is a small-scale evaluation for research-engineering practice, not a benchmark and not a claim of real vulnerability discovery.

## Results

| Metric | Value |
|---|---:|
| Total warnings | {metrics['total']} |
| LLM true_positive | {fmt_count(llm_counts, 'true_positive')} |
| LLM false_positive | {fmt_count(llm_counts, 'false_positive')} |
| LLM uncertain | {fmt_count(llm_counts, 'uncertain')} |
| Manual true_positive | {fmt_count(true_counts, 'true_positive')} |
| Manual false_positive | {fmt_count(true_counts, 'false_positive')} |
| Accuracy (excluding uncertain, n={metrics['non_uncertain_total']}) | {fmt_pct(metrics['acc_excl_uncertain'])} |
| Accuracy (counting uncertain as incorrect, n={metrics['definitive_total']}) | {fmt_pct(metrics['acc_count_uncertain'])} |
| LLM false positives (LLM TP, manual FP) | {metrics['llm_false_positives']} |
| LLM false negatives (LLM FP, manual TP) | {metrics['llm_false_negatives']} |

## LLM Mismatches

{render_mismatch_table(mismatches)}
## Limitations
- Small sample size and single project; results are not generalizable.
- Manual labels may contain mistakes or subjective judgments.
- LLM classifications and fix suggestions may be wrong or hallucinated.
- Static analyzer warnings are not the same as real vulnerabilities.
- This workflow is a triage aid, not a substitute for manual security review.
"""
    return report


def main() -> int:
    args = parse_args()
    input_path = Path(args.input)
    output_path = Path(args.output)

    if not input_path.exists():
        print(f"Error: input file not found: {input_path}", file=sys.stderr)
        print("Run verify.py and fill true_verdict before generating the report.", file=sys.stderr)
        return 1

    try:
        df = pd.read_csv(input_path)
    except Exception as exc:
        print(f"Error: failed to read CSV {input_path}: {exc}", file=sys.stderr)
        return 1

    required_cols = {
        "warning",
        "file",
        "line",
        "check_id",
        "llm_verdict",
        "llm_confidence",
        "true_verdict",
        "notes",
    }
    missing = required_cols - set(df.columns)
    if missing:
        print(f"Error: verification CSV missing columns: {', '.join(sorted(missing))}", file=sys.stderr)
        return 1

    df["true_verdict_norm"] = df["true_verdict"].map(normalize_verdict)
    df["llm_verdict_norm"] = df["llm_verdict"].map(normalize_verdict)
    if "notes" not in df.columns:
        df["notes"] = ""
    df["notes"] = df["notes"].astype("string").fillna("").astype(str)

    empty_mask = df["true_verdict_norm"] == ""
    empty_count = int(empty_mask.sum())
    if empty_count > 0:
        print(
            f"Error: verification.csv has {empty_count} row(s) with empty true_verdict. "
            "Fill them with true_positive or false_positive before generating the report.",
            file=sys.stderr,
        )
        return 1

    invalid_true = sorted(set(df["true_verdict_norm"]) - VALID_TRUE_VERDICTS)
    if invalid_true:
        print(
            "Error: true_verdict contains invalid values: "
            + ", ".join(invalid_true)
            + ". Allowed: true_positive, false_positive",
            file=sys.stderr,
        )
        return 1

    # LLM verdicts can include uncertain/error-null in records; report them as-is if present.
    metrics = compute_metrics(df)
    report = build_report(args.project, metrics)
    output_path.write_text(report, encoding="utf-8")
    print(f"Wrote report to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
