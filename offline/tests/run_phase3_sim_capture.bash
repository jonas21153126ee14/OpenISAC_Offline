#!/usr/bin/env bash
# Run a bounded Phase 3 UE-uplink-TX / BS-uplink-RX capture in TDD or FDD mode.
set -euo pipefail

if [[ $# -lt 3 || $# -gt 4 ]]; then
    echo "usage: $0 BUILD_DIR NEW_OUTPUT_DIR tdd|fdd [RUN_SECONDS]" >&2
    exit 2
fi

BUILD_DIR="$(realpath "$1")"
OUTPUT_DIR="$(realpath -m "$2")"
MODE="$3"
RUN_SECONDS="${4:-6}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(realpath "$SCRIPT_DIR/../..")"
export OPENISAC_ASSET_DIR="$ROOT_DIR"

if [[ "$MODE" != "tdd" && "$MODE" != "fdd" ]]; then
    echo "duplex mode must be tdd or fdd" >&2
    exit 2
fi
if [[ -e "$OUTPUT_DIR" ]]; then
    echo "refusing to reuse Phase 3 output directory: $OUTPUT_DIR" >&2
    exit 2
fi
mkdir "$OUTPUT_DIR"
LOG_DIR="$BUILD_DIR/run/phase3_${MODE}"
mkdir -p "$LOG_DIR"

cp "$ROOT_DIR/config/BS_Sim_Record.yaml" "$BUILD_DIR/BS.yaml"
cp "$ROOT_DIR/config/UE_Sim_Record.yaml" "$BUILD_DIR/UE.yaml"
sed -i \
    -e "s/session: oisac_sim/session: oisac_phase3_${MODE}/" \
    -e "s/duplex_mode: tdd/duplex_mode: $MODE/" \
    -e 's/cfo_hz: 5000.0/cfo_hz: 0.0/' \
    -e 's/predictive_delay: true/predictive_delay: false/' \
    -e 's/enable_sensing_rx: true/enable_sensing_rx: false/' \
    -e 's/rx_channel_count: 4/rx_channel_count: 0/' \
    -e 's/mono_sensing_output_enabled: true/mono_sensing_output_enabled: false/' \
    -e 's/bi_enabled: true/bi_enabled: false/' \
    -e 's/bi_sensing_output_enabled: true/bi_sensing_output_enabled: false/' \
    -e "/^offline_recorder:/,\$ s#output_dir: ./data/sim_record_run001#output_dir: $OUTPUT_DIR#" \
    -e '/^offline_recorder:/,$ s/profile: isac_full/profile: communication_full/' \
    -e '/^offline_recorder:/,$ s/start_trigger: first_payload/start_trigger: immediate/' \
    -e '/^offline_recorder:/,$ s/queue_capacity_frames: 256/queue_capacity_frames: 64/' \
    -e '/^offline_recorder:/,$ s/max_frames: 100/max_frames: 12/' \
    "$BUILD_DIR/BS.yaml" "$BUILD_DIR/UE.yaml"
sed -i \
    -e "s/dataset_id: sim_record_run001_bs/dataset_id: phase3_bs_${MODE}/" \
    "$BUILD_DIR/BS.yaml"
sed -i \
    -e "s/dataset_id: sim_record_run001_ue/dataset_id: phase3_ue_${MODE}/" \
    "$BUILD_DIR/UE.yaml"

if [[ "${POWER_CONTROL_PHASE3_OPTIMIZER:-false}" == "true" ]]; then
    sed -i \
        -e '/^power_control:/,/^# ===== Downlink =====/ s/^  enabled: false.*$/  enabled: true/' \
        -e '/^power_control:/,/^# ===== Downlink =====/ s/^  optimizer_enabled: false.*$/  optimizer_enabled: true/' \
        -e '/^  optimizer_enabled: true/a\
  optimizer_sensing_mode: MF\
  optimizer_average_power: 1.0\
  optimizer_peak_power: 4.0\
  optimizer_minimum_average_rate: 2.0\
  optimizer_ber_threshold: 0.0001\
  optimizer_communication_noise: 0.000001\
  optimizer_coherent_symbols: 16\
  optimizer_bilevel_max_iterations: 100\
  optimizer_dual_search_rate_samples: 31\
  optimizer_dual_search_power_samples: 41\
  csi_ewma_alpha: 0.5\
  csi_min_observations: 2\
  optimizer_update_interval_frames: 4\
  csi_normalize_mean_gain: true\
  csi_target_mean_gain: 1.0\
  csi_channel_gain_floor: 0.001\
  optimizer_activation_lead_frames: 8\
  optimizer_plan_id_base: 3000' \
        -e 's/max_frames: 12/max_frames: 40/' \
        "$BUILD_DIR/BS.yaml"
fi

if [[ "${POWER_CONTROL_PHASE4_DYNAMIC:-false}" == "true" ]]; then
    sed -i \
        -e '/^power_control:/,/^# ===== Downlink =====/ s/^  enabled: false.*$/  enabled: true/' \
        -e '/^power_control:/,/^# ===== Downlink =====/ s/^  dynamic_enabled: false.*$/  dynamic_enabled: true/' \
        -e '/^power_control:/,/^# ===== Downlink =====/ s/^  optimizer_minimum_average_rate: 2.0$/  optimizer_minimum_average_rate: 8.0/' \
        -e '/^power_control:/,/^# ===== Downlink =====/ s/^  optimizer_update_interval_frames: 4$/  optimizer_update_interval_frames: 128/' \
        -e '/^power_control:/,/^# ===== Downlink =====/ s/^  optimizer_activation_lead_frames: 8$/  optimizer_activation_lead_frames: 64/' \
        -e '/^  dynamic_enabled: true/a\
  dynamic_announcement_interval_frames: 16\
  dynamic_maximum_announcement_retries: 0' \
        -e '/^offline_recorder:/,$ s/max_frames: 40/max_frames: 80/' \
        -e '/^offline_recorder:/,$ s/max_frames: 12/max_frames: 80/' \
        -e '/^offline_recorder:/,$ s/frame_stride: 1/frame_stride: 16/' \
        "$BUILD_DIR/BS.yaml" "$BUILD_DIR/UE.yaml"
fi

cd "$BUILD_DIR"
./ChannelSimulator BS.yaml >"$LOG_DIR/phase3_${MODE}_sim.log" 2>&1 &
sim_pid=$!
sleep 2
./BS >"$LOG_DIR/phase3_${MODE}_bs.log" 2>&1 &
bs_pid=$!
sleep 1
./UE >"$LOG_DIR/phase3_${MODE}_ue.log" 2>&1 &
ue_pid=$!
python3 -B "$ROOT_DIR/offline/tests/send_udp_payloads.py" \
    --port 50002 \
    --duration "$((RUN_SECONDS + 2))" \
    >"$LOG_DIR/phase3_${MODE}_udp.log" 2>&1 &
udp_pid=$!
dl_udp_pid=""
if [[ "${POWER_CONTROL_PHASE4_DYNAMIC:-false}" == "true" ]]; then
    python3 -B "$ROOT_DIR/offline/tests/send_udp_payloads.py" \
        --port 50000 \
        --duration "$((RUN_SECONDS + 2))" \
        --interval 0.02 \
        >"$LOG_DIR/phase4_${MODE}_downlink_udp.log" 2>&1 &
    dl_udp_pid=$!
fi

stop_processes() {
    kill -INT "$bs_pid" "$ue_pid" 2>/dev/null || true
    for _ in $(seq 1 30); do
        local any_alive=false
        for pid in "$bs_pid" "$ue_pid"; do
            if kill -0 "$pid" 2>/dev/null; then
                any_alive=true
            fi
        done
        if [[ "$any_alive" == false ]]; then
            break
        fi
        sleep 1
    done
    kill -TERM "$bs_pid" "$ue_pid" 2>/dev/null || true
    sleep 2
    kill -KILL "$bs_pid" "$ue_pid" 2>/dev/null || true
    kill -TERM "$udp_pid" 2>/dev/null || true
    if [[ -n "$dl_udp_pid" ]]; then
        kill -TERM "$dl_udp_pid" 2>/dev/null || true
    fi

    kill -INT "$sim_pid" 2>/dev/null || true
    for _ in $(seq 1 10); do
        if ! kill -0 "$sim_pid" 2>/dev/null; then
            return
        fi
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
wait "$udp_pid" 2>/dev/null || true
if [[ -n "$dl_udp_pid" ]]; then
    wait "$dl_udp_pid" 2>/dev/null || true
fi
wait "$sim_pid" 2>/dev/null || true
trap - EXIT INT TERM

if grep -q '\[ERROR\]' \
    "$LOG_DIR/phase3_${MODE}_bs.log" \
    "$LOG_DIR/phase3_${MODE}_ue.log" \
    "$LOG_DIR/phase3_${MODE}_sim.log"; then
    echo "Phase 3 $MODE simulation emitted an error; inspect $LOG_DIR/phase3_${MODE}_*.log" >&2
    exit 1
fi

python3 -B "$ROOT_DIR/offline/tests/validate_phase3_capture.py" \
    "$OUTPUT_DIR/phase3_bs_${MODE}" \
    "$OUTPUT_DIR/phase3_ue_${MODE}" \
    --duplex-mode "$MODE"
