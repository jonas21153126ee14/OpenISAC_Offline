#!/usr/bin/env bash
# Run paired communication_full and sensing_full simulations for one channel/SNR point.
set -euo pipefail

if [[ $# -lt 5 || $# -gt 6 ]]; then
    echo "usage: $0 BUILD_DIR NEW_OUTPUT_DIR CHANNEL_PROFILE SNR_DB RESULT_DIR [RUN_SECONDS]" >&2
    exit 2
fi

BUILD_DIR="$(realpath "$1")"
OUTPUT_DIR="$(realpath -m "$2")"
CHANNEL_PROFILE="$3"
SNR_DB="$4"
RESULT_DIR="$(realpath -m "$5")"
RUN_SECONDS="${6:-10}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(realpath "$SCRIPT_DIR/../..")"
export OPENISAC_ASSET_DIR="$ROOT_DIR"

if [[ -e "$OUTPUT_DIR" || -e "$RESULT_DIR" ]]; then
    echo "refusing to reuse output/result directory" >&2
    exit 2
fi
mkdir -p "$OUTPUT_DIR" "$RESULT_DIR"

run_mode() {
    local mode="$1"
    local recording="$OUTPUT_DIR/$mode"
    local analysis="$RESULT_DIR/$mode"
    local token="${CHANNEL_PROFILE}_snr${SNR_DB}_${mode}"
    local log_dir="$BUILD_DIR/run/$token"
    mkdir -p "$recording" "$analysis" "$log_dir"

    python3 -B "$ROOT_DIR/scripts/configure_power_control_isac_sim.py" \
        --bs-template "$ROOT_DIR/config/BS_Sim_Record.yaml" \
        --ue-template "$ROOT_DIR/config/UE_Sim_Record.yaml" \
        --bs-output "$BUILD_DIR/BS.yaml" \
        --ue-output "$BUILD_DIR/UE.yaml" \
        --recording "$recording" \
        --channel-profile "$CHANNEL_PROFILE" \
        --snr-db "$SNR_DB" \
        --capture-mode "$mode"
    cp "$recording/run.json" "$analysis/run.json"
    if [[ "$mode" == "communication" ]]; then
        cp "$recording/run.json" "$RESULT_DIR/run.json"
    fi

    cd "$BUILD_DIR"
    ./ChannelSimulator BS.yaml >"$log_dir/${token}_sim.log" 2>&1 &
    local sim_pid=$!
    sleep 2
    ./UE >"$log_dir/${token}_ue.log" 2>&1 &
    local ue_pid=$!
    sleep 0.5
    ./BS >"$log_dir/${token}_bs.log" 2>&1 &
    local bs_pid=$!
    sleep 0.5
    python3 -B "$SCRIPT_DIR/send_udp_payloads.py" \
        --port 50000 --duration "$((RUN_SECONDS + 2))" --interval 0.02 \
        >"$log_dir/${token}_downlink_udp.log" 2>&1 &
    local dl_udp_pid=$!
    python3 -B "$SCRIPT_DIR/send_udp_payloads.py" \
        --port 50002 --duration "$((RUN_SECONDS + 2))" --interval 0.02 \
        >"$log_dir/${token}_uplink_udp.log" 2>&1 &
    local ul_udp_pid=$!

    stop_processes() {
        kill -INT "$bs_pid" "$ue_pid" 2>/dev/null || true
        for _ in $(seq 1 30); do
            local any_alive=false
            for pid in "$bs_pid" "$ue_pid"; do
                if kill -0 "$pid" 2>/dev/null; then any_alive=true; fi
            done
            if [[ "$any_alive" == false ]]; then break; fi
            sleep 1
        done
        kill -TERM "$bs_pid" "$ue_pid" 2>/dev/null || true
        sleep 1
        kill -KILL "$bs_pid" "$ue_pid" 2>/dev/null || true
        kill -TERM "$dl_udp_pid" "$ul_udp_pid" 2>/dev/null || true
        kill -INT "$sim_pid" 2>/dev/null || true
        for _ in $(seq 1 10); do
            if ! kill -0 "$sim_pid" 2>/dev/null; then return; fi
            sleep 1
        done
        kill -TERM "$sim_pid" 2>/dev/null || true
        sleep 1
        kill -KILL "$sim_pid" 2>/dev/null || true
    }
    trap stop_processes EXIT INT TERM

    sleep "$RUN_SECONDS"
    stop_processes
    wait "$bs_pid" 2>/dev/null || true
    wait "$ue_pid" 2>/dev/null || true
    wait "$dl_udp_pid" 2>/dev/null || true
    wait "$ul_udp_pid" 2>/dev/null || true
    wait "$sim_pid" 2>/dev/null || true
    trap - EXIT INT TERM

    if grep -q '\[ERROR\]' "$log_dir/${token}_sim.log" "$log_dir/${token}_bs.log" "$log_dir/${token}_ue.log"; then
        echo "$token emitted an OpenISAC error" >&2
        exit 1
    fi
    python3 -B "$SCRIPT_DIR/validate_power_control_isac_point.py" \
        "$recording" --mode "$mode" --output "$analysis/point_validation.json"

    if [[ "$mode" == "communication" ]]; then
        python3 -B "$ROOT_DIR/scripts/analyze_communication_recording.py" \
            "$recording" --output "$analysis/communication" \
            --no-plots --no-open-plots --allow-anomalies
        python3 -B "$ROOT_DIR/scripts/analyze_power_control_safety.py" \
            "$recording" --output "$analysis/safety"
    else
        python3 -B "$ROOT_DIR/scripts/analyze_sensing_recording.py" \
            "$recording" --output "$analysis/sensing" \
            --no-plots --no-videos --no-open-plots --allow-anomalies
    fi
    echo "Power Control $mode point complete: $token"
}

for selected_mode in ${POWER_CONTROL_ISAC_MODES:-communication sensing}; do
    if [[ "$selected_mode" != "communication" && "$selected_mode" != "sensing" ]]; then
        echo "POWER_CONTROL_ISAC_MODES contains invalid mode: $selected_mode" >&2
        exit 2
    fi
    run_mode "$selected_mode"
done
echo "Power Control paired full-ISAC point complete: ${CHANNEL_PROFILE}_snr${SNR_DB}"
