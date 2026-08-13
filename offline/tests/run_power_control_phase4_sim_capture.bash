#!/usr/bin/env bash
# Exercise Phase3 CSI optimization plus Phase4 announce/ACK/activation.
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
    echo "usage: $0 BUILD_DIR NEW_OUTPUT_DIR [RUN_SECONDS]" >&2
    exit 2
fi

BUILD_DIR="$(realpath "$1")"
OUTPUT_DIR="$(realpath -m "$2")"
RUN_SECONDS="${3:-10}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

POWER_CONTROL_PHASE3_OPTIMIZER=true \
POWER_CONTROL_PHASE4_DYNAMIC=true \
    bash "$SCRIPT_DIR/run_phase3_sim_capture.bash" \
        "$BUILD_DIR" "$OUTPUT_DIR" tdd "$RUN_SECONDS"

python3 -B "$SCRIPT_DIR/validate_power_control_phase4_capture.py" \
    "$OUTPUT_DIR/phase3_bs_tdd" \
    "$OUTPUT_DIR/phase3_ue_tdd"
