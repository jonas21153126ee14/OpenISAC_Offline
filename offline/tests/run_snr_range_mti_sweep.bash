#!/usr/bin/env bash
# Run the nine long-record SNR/range scenarios used for MTI regression evidence.
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
    echo "usage: $0 BUILD_DIR SWEEP_OUTPUT_DIR [--resume]" >&2
    exit 2
fi

BUILD_DIR="$(realpath "$1")"
SWEEP_DIR="$(realpath -m "$2")"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(realpath "$SCRIPT_DIR/../..")"
RESUME="${3:-}"

if [[ -n "$RESUME" && "$RESUME" != "--resume" ]]; then
    echo "third argument must be --resume" >&2
    exit 2
fi

if [[ -e "$SWEEP_DIR" ]]; then
    if [[ "$RESUME" != "--resume" || ! -d "$SWEEP_DIR" ]]; then
        echo "refusing to reuse sweep output without --resume: $SWEEP_DIR" >&2
        exit 2
    fi
else
    mkdir -p "$SWEEP_DIR"
fi

# SNR(dB), moving-target range(m), launch order, launch gap(s).
SCENARIOS=(
    "40 50 bs-first 1"
    "40 150 ue-first 5"
    "40 300 bs-first 10"
    "20 50 ue-first 1"
    "20 150 bs-first 5"
    "20 300 ue-first 10"
    "18 50 bs-first 1"
    "18 150 ue-first 5"
    "18 300 bs-first 10"
)

for values in "${SCENARIOS[@]}"; do
    read -r snr range start_order start_gap <<<"$values"
    scenario="snr${snr}_range$(printf '%03d' "$range")"
    scenario_dir="$SWEEP_DIR/$scenario"
    driver_log="$SWEEP_DIR/${scenario}.driver.log"
    if [[ -d "$scenario_dir" && "$RESUME" == "--resume" ]]; then
        communication_report="$scenario_dir/analysis/communication/communication_report.json"
        sensing_report="$scenario_dir/analysis/sensing/sensing_report.json"
        if [[ -f "$communication_report" && -f "$sensing_report" ]] &&
           [[ "$(jq -r '.links.downlink.matched_frames >= 300 and .links.uplink.matched_frames >= 300' "$communication_report")" == "true" ]]; then
            echo "[$(date --iso-8601=seconds)] SKIP completed $scenario"
            continue
        fi
        echo "cannot resume over incomplete or failed scenario: $scenario_dir" >&2
        exit 1
    fi
    echo "[$(date --iso-8601=seconds)] START $scenario order=$start_order gap=${start_gap}s"
    if ! bash "$SCRIPT_DIR/run_record_analysis_scenario.bash" \
        "$BUILD_DIR" "$scenario_dir" "$scenario" \
        "$start_order" "$start_gap" "$snr" 0.0 "$range" 20 \
        340 300 allow-anomalies >"$driver_log" 2>&1; then
        echo "scenario failed: $scenario (tail of $driver_log)" >&2
        tail -80 "$driver_log" >&2
        exit 1
    fi
    echo "[$(date --iso-8601=seconds)] PASS $scenario"
done

python3 -B "$ROOT_DIR/scripts/summarize_snr_range_mti_sweep.py" "$SWEEP_DIR"
echo "sweep_passed=$SWEEP_DIR"
