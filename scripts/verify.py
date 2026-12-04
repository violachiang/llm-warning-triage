#!/usr/bin/env python3
"""Build a manual verification CSV from triage results.

Usage:
    python scripts/verify.py [--input results.json] [--output verification.csv]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create verification CSV for manual labeling.")
    parser.add_argument("--input", default="results.json", help="Path to triage results JSON.")
    parser.add_argument("--output", default="verification.csv", help="Path to output CSV.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    input_path = Path(args.input)
    output_path = Path(args.output)

    if not input_path.exists():
        print(f"Error: input file not found: {input_path}", file=sys.stderr)
        print("Run triage.py first to generate results.json.", file=sys.stderr)
        return 1

    try:
        data = json.loads(input_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"Error: invalid JSON in {input_path}: {exc}", file=sys.stderr)
        return 1

    if not isinstance(data, list):
        print(f"Error: expected a JSON list in {input_path}", file=sys.stderr)
        return 1

    rows = []
    for item in data:
        if not isinstance(item, dict):
            print("[warn] Skipping non-object item in results.json", file=sys.stderr)
            continue
        rows.append(
            {
                "warning": item.get("warning", ""),
                "file": item.get("file", ""),
                "line": item.get("line", ""),
                "check_id": item.get("check_id", ""),
                "llm_verdict": item.get("verdict", ""),
                "llm_confidence": item.get("confidence", ""),
                # Left empty for manual verification.
                "true_verdict": "",
                "notes": "",
            }
        )

    df = pd.DataFrame(
        rows,
        columns=[
            "warning",
            "file",
            "line",
            "check_id",
            "llm_verdict",
            "llm_confidence",
            "true_verdict",
            "notes",
        ],
    )
    df.to_csv(output_path, index=False)

    print(f"Wrote {len(df)} row(s) to {output_path}")
    print("Open verification.csv and fill true_verdict with true_positive / false_positive for each row.")
    print("Use the notes column for any brief explanation or uncertainty.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
