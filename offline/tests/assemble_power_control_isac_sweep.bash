#!/usr/bin/env bash
# Merge a complete communication sweep with primary/override sensing sweeps.
set -euo pipefail

if [[ $# -ne 8 ]]; then
    echo "usage: $0 COMM_RAW COMM_RESULTS SENSING_RAW SENSING_RESULTS SENSING_OVERRIDE_RAW SENSING_OVERRIDE_RESULTS NEW_RAW NEW_RESULTS" >&2
    exit 2
fi

COMM_RAW="$(realpath "$1")"
COMM_RESULTS="$(realpath "$2")"
SENSING_RAW="$(realpath "$3")"
SENSING_RESULTS="$(realpath "$4")"
SENSING_OVERRIDE_RAW="$(realpath "$5")"
SENSING_OVERRIDE_RESULTS="$(realpath "$6")"
NEW_RAW="$(realpath -m "$7")"
NEW_RESULTS="$(realpath -m "$8")"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(realpath "$SCRIPT_DIR/../..")"

if [[ -e "$NEW_RAW" || -e "$NEW_RESULTS" ]]; then
    echo "refusing to reuse assembled sweep directory" >&2
    exit 2
fi
mkdir -p "$NEW_RAW" "$NEW_RESULTS/points"

profiles=(flat_awgn mild_tdl deep_notch_tdl)
snrs=(15 20 25 30)
for profile in "${profiles[@]}"; do
    for snr in "${snrs[@]}"; do
        point="${profile}_snr${snr}"
        sensing_raw_source="$SENSING_RAW/$point/sensing"
        sensing_result_source="$SENSING_RESULTS/points/$point/sensing"
        if [[ -d "$SENSING_OVERRIDE_RAW/$point/sensing" ]]; then
            sensing_raw_source="$SENSING_OVERRIDE_RAW/$point/sensing"
            sensing_result_source="$SENSING_OVERRIDE_RESULTS/points/$point/sensing"
        fi
        if [[ ! -d "$sensing_raw_source" || ! -d "$sensing_result_source" ]]; then
            echo "missing sensing point: $point" >&2
            exit 1
        fi

        mkdir -p "$NEW_RAW/$point" "$NEW_RESULTS/points/$point"
        ln -s "$COMM_RAW/$point/communication" "$NEW_RAW/$point/communication"
        ln -s "$sensing_raw_source" "$NEW_RAW/$point/sensing"
        cp -a "$COMM_RESULTS/points/$point/communication" "$NEW_RESULTS/points/$point/"
        cp -a "$sensing_result_source" "$NEW_RESULTS/points/$point/"
        cp "$COMM_RESULTS/points/$point/run.json" "$NEW_RESULTS/points/$point/run.json"
    done
done

python3 -B "$ROOT_DIR/scripts/summarize_power_control_isac_sweep.py" \
    "$NEW_RAW" --point-results "$NEW_RESULTS/points" --output "$NEW_RESULTS"
echo "Power Control assembled full-ISAC sweep: $NEW_RESULTS"
