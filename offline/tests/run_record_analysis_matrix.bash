#!/usr/bin/env bash
# Exercise different launch orders, launch gaps, and channel settings.
set -euo pipefail

if [[ $# -ne 2 ]]; then
    echo "usage: $0 BUILD_DIR NEW_MATRIX_OUTPUT_DIR" >&2
    exit 2
fi

BUILD_DIR="$(realpath "$1")"
MATRIX_DIR="$(realpath -m "$2")"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ -e "$MATRIX_DIR" ]]; then
    echo "refusing to reuse matrix output: $MATRIX_DIR" >&2
    exit 2
fi
mkdir "$MATRIX_DIR"

bash "$SCRIPT_DIR/run_record_analysis_scenario.bash" \
    "$BUILD_DIR" "$MATRIX_DIR/baseline" baseline \
    bs-first 1 40.0 5000.0 30.0 10

bash "$SCRIPT_DIR/run_record_analysis_scenario.bash" \
    "$BUILD_DIR" "$MATRIX_DIR/bs_early" bs_early \
    bs-first 12 25.0 0.0 42.0 10

bash "$SCRIPT_DIR/run_record_analysis_scenario.bash" \
    "$BUILD_DIR" "$MATRIX_DIR/ue_early" ue_early \
    ue-first 8 32.0 1500.0 55.0 10

python3 -B "$SCRIPT_DIR/../../scripts/verify_analysis_scenarios.py" \
    "$MATRIX_DIR/baseline/data" \
    "$MATRIX_DIR/bs_early/data" \
    "$MATRIX_DIR/ue_early/data" \
    --output-root "$MATRIX_DIR/combined_verification"

echo "matrix_passed=$MATRIX_DIR"
