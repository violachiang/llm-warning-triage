#!/usr/bin/env bash
# Run cppcheck on a target C project and collect warnings into warnings.txt.
# Usage: ./scripts/run_cppcheck.sh <target_dir>

set -euo pipefail

usage() {
  echo "Usage: $0 <target_dir>" >&2
  echo "Example: $0 target/my-c-project" >&2
}

if [[ $# -ne 1 ]]; then
  usage
  exit 1
fi

TARGET_DIR="$1"

# Check cppcheck availability.
if ! command -v cppcheck >/dev/null 2>&1; then
  echo "Error: cppcheck is not installed or not on PATH." >&2
  echo "Install it with: sudo apt-get install cppcheck" >&2
  exit 1
fi

# Check target directory exists and is a directory.
if [[ ! -d "$TARGET_DIR" ]]; then
  echo "Error: target directory does not exist: $TARGET_DIR" >&2
  exit 1
fi

# Check target directory is not empty.
if [[ -z "$(find "$TARGET_DIR" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
  echo "Error: target directory is empty: $TARGET_DIR" >&2
  echo "Clone a small C project into the target directory first." >&2
  exit 1
fi

OUTPUT_FILE="warnings.txt"

echo "Running cppcheck on: $TARGET_DIR"
echo "Writing warnings to: $OUTPUT_FILE"

# Run cppcheck with the requested checks and template.
# --template controls the output format parsed by triage.py.
cppcheck --enable=warning,style,performance,portability \
  --template='{file}:{line}:{severity}:{id}:{message}' \
  --output-file="$OUTPUT_FILE" \
  "$TARGET_DIR"

# Count non-empty warning lines.
WARNING_COUNT=$(grep -cve '^\s*$' "$OUTPUT_FILE" || true)
echo "Collected $WARNING_COUNT warning(s) in $OUTPUT_FILE"
