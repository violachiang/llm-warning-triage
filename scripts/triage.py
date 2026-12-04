#!/usr/bin/env python3
"""Parse cppcheck warnings, collect code context, and classify with an LLM.

Usage:
    python scripts/triage.py [--input warnings.txt] [--output results.json]
                             [--limit N] [--model ID] [--sleep SECONDS]

Environment:
    OPENROUTER_API_KEY must be set. The script never hardcodes secrets.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from openai import OpenAI

# Default model on OpenRouter's free tier. Override with --model.
DEFAULT_MODEL = "google/gemma-4-31b-it:free"

# OpenRouter endpoint (wire-compatible with the OpenAI SDK).
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

# Number of surrounding source lines on each side of the target line.
CONTEXT_RADIUS = 4

# Allowed verdicts and required JSON keys for post-hoc validation.
VERDICTS = {"true_positive", "false_positive", "uncertain"}
REQUIRED_KEYS = {"verdict", "root_cause", "fix_suggestion", "confidence"}

SYSTEM_PROMPT = (
    "You are a security engineer triaging a static analyzer warning. "
    "Classify the warning based on the code context. "
    "Be conservative: if the context is insufficient, return uncertain.\n\n"
    "Return ONLY a JSON object with exactly these keys:\n"
    '  "verdict": one of "true_positive", "false_positive", "uncertain"\n'
    '  "root_cause": short explanation of the actual issue\n'
    '  "fix_suggestion": short suggested fix\n'
    '  "confidence": number between 0.0 and 1.0\n'
    "No markdown, no backticks, no extra text."
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Triage cppcheck warnings with an LLM.")
    parser.add_argument("--input", default="warnings.txt", help="Path to cppcheck warnings file.")
    parser.add_argument("--output", default="results.json", help="Path to output JSON file.")
    parser.add_argument("--limit", type=int, default=None, help="Only process first N warnings.")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="OpenRouter model ID.")
    parser.add_argument(
        "--sleep",
        type=float,
        default=3.5,
        help="Seconds to sleep between requests (default 3.5, ~17 req/min under OpenRouter's 20/min free limit).",
    )
    return parser.parse_args()


def parse_warning_line(line: str) -> dict[str, Any] | None:
    """Parse a cppcheck warning line: file:line:severity:id:message."""
    raw = line.rstrip("\n")
    if not raw.strip():
        return None

    parts = raw.split(":", 4)
    if len(parts) != 5:
        print(f"[warn] Skipping malformed line (expected 5 fields): {raw}", file=sys.stderr)
        return None

    file_path, line_no, severity, check_id, message = parts
    if not line_no.isdigit():
        print(f"[warn] Skipping malformed line (line not numeric): {raw}", file=sys.stderr)
        return None

    return {
        "warning": raw,
        "file": file_path,
        "line": int(line_no),
        "severity": severity,
        "check_id": check_id,
        "message": message,
    }


def extract_code_context(file_path: str, line_no: int, radius: int = CONTEXT_RADIUS) -> str:
    """Extract source lines around line_no with line numbers prefixed."""
    path = Path(file_path)
    if not path.exists() or not path.is_file():
        return f"[code context unavailable: file not found: {file_path}]"

    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return f"[code context unavailable: {exc}]"

    if not lines:
        return "[code context unavailable: empty file]"

    idx = max(0, line_no - 1)
    start = max(0, idx - radius)
    end = min(len(lines), idx + radius + 1)

    snippet_lines = []
    for i in range(start, end):
        prefix = ">" if i == idx else " "
        snippet_lines.append(f"{prefix} {i + 1:5d} | {lines[i]}")
    return "\n".join(snippet_lines)


def build_user_prompt(warning: dict[str, Any], context: str) -> str:
    """Build the user prompt sent to the LLM."""
    return (
        "Triage this static analyzer warning.\n\n"
        f"Warning: {warning['warning']}\n"
        f"File: {warning['file']}\n"
        f"Line: {warning['line']}\n"
        f"Severity: {warning['severity']}\n"
        f"Check ID: {warning['check_id']}\n"
        f"Message: {warning['message']}\n\n"
        "Code context:\n"
        f"{context}\n\n"
        "Return ONLY the JSON object described in the system prompt."
    )


def validate_triage(data: Any) -> dict[str, Any]:
    """Validate and normalize the model's JSON against the expected schema."""
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object, got {type(data).__name__}")

    missing = REQUIRED_KEYS - data.keys()
    if missing:
        raise ValueError(f"Missing required keys: {sorted(missing)}")

    verdict = data["verdict"]
    if verdict not in VERDICTS:
        raise ValueError(f"Invalid verdict: {verdict!r}")

    confidence = data["confidence"]
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        raise ValueError(f"Invalid confidence type: {type(confidence).__name__}")
    confidence = float(confidence)
    if not (0.0 <= confidence <= 1.0):
        raise ValueError(f"Confidence out of range: {confidence}")

    root_cause = str(data["root_cause"]).strip()
    fix_suggestion = str(data["fix_suggestion"]).strip()
    if not root_cause:
        raise ValueError("Empty root_cause")
    if not fix_suggestion:
        raise ValueError("Empty fix_suggestion")

    return {
        "verdict": verdict,
        "root_cause": root_cause,
        "fix_suggestion": fix_suggestion,
        "confidence": confidence,
    }


def _looks_like_rate_limit(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "429" in msg or "rate_limit" in msg or "rate limit" in msg or "too many requests" in msg


def classify_warning(
    client: OpenAI,
    warning: dict[str, Any],
    model: str,
    max_retries: int = 3,
    base_backoff: float = 10.0,
) -> dict[str, Any]:
    """Call the LLM for one warning, with retries on rate limits."""
    context = extract_code_context(warning["file"], warning["line"])
    user_prompt = build_user_prompt(warning, context)

    last_exc: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0,
            )
            content = response.choices[0].message.content
            if not content:
                raise ValueError("Empty response content from model")
            data = json.loads(content)
            return validate_triage(data)
        except Exception as exc:
            last_exc = exc
            if attempt < max_retries and _looks_like_rate_limit(exc):
                sleep = base_backoff * attempt
                print(
                    f"  [retry {attempt}/{max_retries - 1}] rate limited; sleeping {sleep:.0f}s",
                    file=sys.stderr,
                )
                time.sleep(sleep)
                continue
            raise

    assert last_exc is not None
    raise last_exc


def main() -> int:
    args = parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)

    if not input_path.exists():
        print(f"Error: input file not found: {input_path}", file=sys.stderr)
        return 1

    api_key = os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        print("Error: OPENROUTER_API_KEY is not set in the environment.", file=sys.stderr)
        print("Set it with: export OPENROUTER_API_KEY='sk-or-v1-...'", file=sys.stderr)
        return 1

    warnings: list[dict[str, Any]] = []
    for line in input_path.read_text(encoding="utf-8", errors="replace").splitlines():
        parsed = parse_warning_line(line)
        if parsed is not None:
            warnings.append(parsed)

    if args.limit is not None:
        if args.limit < 0:
            print("Error: --limit must be >= 0", file=sys.stderr)
            return 1
        warnings = warnings[: args.limit]

    if not warnings:
        print("No warnings to triage. Writing empty results.json.")
        output_path.write_text("[]\n", encoding="utf-8")
        return 0

    client = OpenAI(
        base_url=OPENROUTER_BASE_URL,
        api_key=api_key,
        default_headers={
            "HTTP-Referer": "https://github.com/violachiang/LLM-Assisted-Static-Analyzer-Warning-Triage",
            "X-OpenRouter-Title": "LLM Warning Triage",
        },
    )

    total = len(warnings)
    results: list[dict[str, Any]] = []

    for i, warning in enumerate(warnings, start=1):
        print(f"[{i}/{total}] {warning['file']}:{warning['line']} {warning['check_id']}")

        record: dict[str, Any] = {
            "warning": warning["warning"],
            "file": warning["file"],
            "line": warning["line"],
            "severity": warning["severity"],
            "check_id": warning["check_id"],
            "message": warning["message"],
        }

        try:
            triage = classify_warning(client, warning, args.model)
            record.update(triage)
            record["error"] = None
        except Exception as exc:
            print(f"  [error] {exc}", file=sys.stderr)
            record.update(
                {
                    "verdict": None,
                    "root_cause": None,
                    "fix_suggestion": None,
                    "confidence": None,
                    "error": str(exc),
                }
            )

        results.append(record)

        if i < total and args.sleep > 0:
            time.sleep(args.sleep)

    output_path.write_text(
        json.dumps(results, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    ok = sum(1 for r in results if r.get("error") is None)
    failed = total - ok
    print(f"Wrote {len(results)} result(s) to {output_path} ({ok} ok, {failed} failed)")
    if failed:
        print(
            "Some rows have verdict=null and an error message. Re-run those individually "
            "with --limit 1 on a filtered input, or increase --sleep if rate-limited.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())