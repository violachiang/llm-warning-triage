#!/usr/bin/env bash
set -euo pipefail

in="${1:-warnings_raw.txt}"
out="${2:-warnings.txt}"

ids='resourceLeak|memleak|nullPointerRedundantCheck|nullPointerOutOfResources|nullPointerOutOfMemory|unsafeClassCanLeak|uninitvar|legacyUninitvar|unusedAllocatedMemory|nullPointerArithmeticOutOfMemory|nullPointerArithmetic|ctunullpointerOutOfMemory|missingReturn|invalidFunctionArgBool|incorrectCharBooleanError|AssignmentAddressToInteger|assertWithSideEffect|invalidPrintfArgType_uint'

awk -F: -v ids="$ids" '
  BEGIN { n=split(ids, a, "|"); for (i=1;i<=n;i++) want[a[i]]=1 }
  ($4 in want) { print }
' "$in" > "$out"

echo "kept $(wc -l < "$out") of $(wc -l < "$in") warnings -> $out"
