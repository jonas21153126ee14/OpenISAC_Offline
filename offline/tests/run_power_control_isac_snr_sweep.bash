#!/usr/bin/env bash
# Execute the fixed 3-channel x 4-SNR full-ISAC validation matrix.
set -euo pipefail

if [[ $# -lt 3 || $# -gt 4 ]]; then
    echo "usage: $0 BUILD_DIR NEW_RAW_ROOT NEW_RESULT_ROOT [RUN_SECONDS]" >&2
    exit 2
fi

BUILD_DIR="$(realpath "$1")"
RAW_ROOT="$(realpath -m "$2")"
RESULT_ROOT="$(realpath -m "$3")"
RUN_SECONDS="${4:-10}"
MODES="${POWER_CONTROL_ISAC_MODES:-isac}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(realpath "$SCRIPT_DIR/../..")"

if [[ -e "$RAW_ROOT" || -e "$RESULT_ROOT" ]]; then
    echo "refusing to reuse sweep output/result directory" >&2
    exit 2
fi
mkdir -p "$RAW_ROOT" "$RESULT_ROOT/points"

read -r -a profiles <<< "${POWER_CONTROL_ISAC_PROFILES:-flat_awgn mild_tdl deep_notch_tdl}"
read -r -a snrs <<< "${POWER_CONTROL_ISAC_SNRS:-15 20 25 30}"
for profile in "${profiles[@]}"; do
    for snr in "${snrs[@]}"; do
        point="${profile}_snr${snr}"
        bash "$SCRIPT_DIR/run_power_control_isac_point.bash" \
            "$BUILD_DIR" "$RAW_ROOT/$point" "$profile" "$snr" \
            "$RESULT_ROOT/points/$point" "$RUN_SECONDS"
    done
done

if [[ "$MODES" == *isac* ||
      ( "$MODES" == *communication* && "$MODES" == *sensing* ) ]]; then
    python3 -B "$ROOT_DIR/scripts/summarize_power_control_isac_sweep.py" \
        "$RAW_ROOT" --point-results "$RESULT_ROOT/points" --output "$RESULT_ROOT"
fi
echo "Power Control full-ISAC sweep complete: $RESULT_ROOT"
