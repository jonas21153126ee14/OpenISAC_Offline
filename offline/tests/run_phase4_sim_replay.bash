#!/usr/bin/env bash
# Capture deterministic downlink simulation frames, then replay UE RX in IQ/grid modes.
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
    echo "usage: $0 BUILD_DIR NEW_OUTPUT_DIR [RUN_SECONDS]" >&2
    exit 2
fi

BUILD_DIR="$(realpath "$1")"
OUTPUT_DIR="$(realpath -m "$2")"
RUN_SECONDS="${3:-8}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(realpath "$SCRIPT_DIR/../..")"

if [[ -e "$OUTPUT_DIR" ]]; then
    echo "refusing to reuse Phase 4 output directory: $OUTPUT_DIR" >&2
    exit 2
fi

bash "$ROOT_DIR/offline/tests/run_phase1_sim_capture.bash" \
    "$BUILD_DIR" \
    "$OUTPUT_DIR" \
    "$RUN_SECONDS"

python3 -B "$ROOT_DIR/offline/tests/validate_phase4_replay.py" \
    "$OUTPUT_DIR/openisac_ue_sim" \
    --node-id ue0 \
    --role ue_downlink_rx \
    --expected-frames 10
