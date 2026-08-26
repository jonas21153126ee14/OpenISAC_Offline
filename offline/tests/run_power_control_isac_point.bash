#!/usr/bin/env bash
# Run one bounded isac_full dynamic Power-Control simulation point.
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
MINIMUM_AVERAGE_RATE="${POWER_CONTROL_MINIMUM_AVERAGE_RATE:-6.0}"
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
    local log_dir="$RESULT_DIR/logs/$token"
    mkdir -p "$recording" "$analysis" "$log_dir"

    python3 -B "$ROOT_DIR/scripts/configure_power_control_isac_sim.py" \
        --bs-template "$ROOT_DIR/config/BS_Sim_Record.yaml" \
        --ue-template "$ROOT_DIR/config/UE_Sim_Record.yaml" \
        --bs-output "$BUILD_DIR/BS.yaml" \
        --ue-output "$BUILD_DIR/UE.yaml" \
        --recording "$recording" \
        --channel-profile "$CHANNEL_PROFILE" \
        --snr-db "$SNR_DB" \
        --capture-mode "$mode" \
        --minimum-average-rate "$MINIMUM_AVERAGE_RATE"
    cp "$recording/run.json" "$analysis/run.json"
    if [[ "$mode" == "communication" || "$mode" == "isac" ]]; then
        cp "$recording/run.json" "$RESULT_DIR/run.json"
    fi

    cd "$BUILD_DIR"
    ./ChannelSimulator BS.yaml >"$log_dir/${token}_sim.log" 2>&1 &
    local sim_pid=$!
    sleep 2
    ./UE >"$log_dir/${token}_ue.log" 2>&1 &
    local ue_pid=$!
    sleep 3
    ./BS >"$log_dir/${token}_bs.log" 2>&1 &
    local bs_pid=$!
    sleep 0.5
    local dl_udp_pid=""
    local ul_udp_pid=""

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
        for pid in "$dl_udp_pid" "$ul_udp_pid"; do
            [[ -n "$pid" ]] && kill -TERM "$pid" 2>/dev/null || true
        done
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

    local bs_root=""
    local ue_root=""
    local acknowledged=false
    for _ in $(seq 1 360); do
        for candidate in "$recording"/*_bs; do
            if [[ -d "$candidate" ]]; then bs_root="$candidate"; break; fi
        done
        for candidate in "$recording"/*_ue; do
            if [[ -d "$candidate" ]]; then ue_root="$candidate"; break; fi
        done
        if [[ -n "$bs_root" && -f "$bs_root/events.jsonl" ]] &&
           grep -q 'power_control_plan_acknowledged' "$bs_root/events.jsonl"; then
            acknowledged=true
            break
        fi
        kill -0 "$bs_pid" 2>/dev/null && kill -0 "$ue_pid" 2>/dev/null || break
        sleep 0.5
    done
    if [[ "$acknowledged" != true ]]; then
        echo "$token did not acknowledge a dynamic plan" >&2
        exit 1
    fi

    python3 -B "$SCRIPT_DIR/send_udp_payloads.py" \
        --port 50000 --duration 2 --interval 0.1 \
        >"$log_dir/${token}_activation_downlink_udp.log" 2>&1
    local activated=false
    for _ in $(seq 1 120); do
        if [[ -n "$bs_root" && -n "$ue_root" &&
              -f "$bs_root/events.jsonl" && -f "$ue_root/events.jsonl" ]] &&
           grep -q 'power_control_plan_activated_bs' "$bs_root/events.jsonl" &&
           grep -q 'power_control_plan_activated_ue' "$ue_root/events.jsonl"; then
            activated=true
            break
        fi
        kill -0 "$bs_pid" 2>/dev/null && kill -0 "$ue_pid" 2>/dev/null || break
        sleep 0.5
    done
    if [[ "$activated" != true ]]; then
        echo "$token did not activate the acknowledged plan" >&2
        exit 1
    fi

    python3 -B "$SCRIPT_DIR/send_udp_payloads.py" \
        --port 50000 --duration "$((RUN_SECONDS + 2))" --interval 0.02 \
        >"$log_dir/${token}_downlink_udp.log" 2>&1 &
    dl_udp_pid=$!
    python3 -B "$SCRIPT_DIR/send_udp_payloads.py" \
        --port 50002 --duration "$((RUN_SECONDS + 2))" --interval 0.02 \
        >"$log_dir/${token}_uplink_udp.log" 2>&1 &
    ul_udp_pid=$!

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
    local validation_args=(
        "$recording"
        --mode "$mode"
        --output "$analysis/point_validation.json"
        --minimum-matched-frame-coverage 0.8
    )
    if [[ "$mode" == "communication" || "$mode" == "isac" ]]; then
        validation_args+=(--minimum-role-frames 1000)
    fi
    python3 -B "$SCRIPT_DIR/validate_power_control_isac_point.py" \
        "${validation_args[@]}"

    if [[ "$mode" == "communication" || "$mode" == "isac" ]]; then
        python3 -B "$ROOT_DIR/scripts/analyze_communication_recording.py" \
            "$recording" --output "$analysis/communication" \
            --no-plots --no-open-plots --allow-anomalies
        python3 -B "$ROOT_DIR/scripts/analyze_power_control_safety.py" \
            "$recording" --output "$analysis/safety"
    fi
    if [[ "$mode" == "sensing" || "$mode" == "isac" ]]; then
        python3 -B "$ROOT_DIR/scripts/analyze_sensing_recording.py" \
            "$recording" --output "$analysis/sensing" \
            --no-plots --no-videos --no-open-plots --allow-anomalies
    fi
    echo "Power Control $mode point complete: $token"
}

for selected_mode in ${POWER_CONTROL_ISAC_MODES:-isac}; do
    if [[ "$selected_mode" != "communication" &&
          "$selected_mode" != "sensing" &&
          "$selected_mode" != "isac" ]]; then
        echo "POWER_CONTROL_ISAC_MODES contains invalid mode: $selected_mode" >&2
        exit 2
    fi
    run_mode "$selected_mode"
done
echo "Power Control isac_full point complete: ${CHANNEL_PROFILE}_snr${SNR_DB}"
