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

cp "$ROOT_DIR/config/BS_Sim_Duplex.yaml" "$BUILD_DIR/BS.yaml"
cp "$ROOT_DIR/config/UE_Sim_Duplex.yaml" "$BUILD_DIR/UE.yaml"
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
    "$BUILD_DIR/BS.yaml" "$BUILD_DIR/UE.yaml"

cat >>"$BUILD_DIR/BS.yaml" <<EOF

offline_recorder:
  enable: true
  output_dir: $OUTPUT_DIR
  dataset_id: phase3_bs_${MODE}
  node_id: bs0
  profile: communication_full
  queue_capacity_frames: 64
  start_frame: 500
  max_frames: 12
  frame_stride: 1
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
EOF

cat >>"$BUILD_DIR/UE.yaml" <<EOF

offline_recorder:
  enable: true
  output_dir: $OUTPUT_DIR
  dataset_id: phase3_ue_${MODE}
  node_id: ue0
  profile: communication_full
  queue_capacity_frames: 64
  start_frame: 100
  max_frames: 12
  frame_stride: 1
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
EOF

cd "$BUILD_DIR"
./ChannelSimulator BS.yaml >"phase3_${MODE}_sim.log" 2>&1 &
sim_pid=$!
sleep 2
./BS >"phase3_${MODE}_bs.log" 2>&1 &
bs_pid=$!
sleep 1
./UE >"phase3_${MODE}_ue.log" 2>&1 &
ue_pid=$!
python3 -B "$ROOT_DIR/offline/tests/send_udp_payloads.py" \
    --port 50002 \
    --duration "$((RUN_SECONDS + 2))" \
    >"phase3_${MODE}_udp.log" 2>&1 &
udp_pid=$!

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
wait "$sim_pid" 2>/dev/null || true
trap - EXIT INT TERM

if grep -q '\[ERROR\]' \
    "phase3_${MODE}_bs.log" \
    "phase3_${MODE}_ue.log" \
    "phase3_${MODE}_sim.log"; then
    echo "Phase 3 $MODE simulation emitted an error; inspect phase3_${MODE}_*.log" >&2
    exit 1
fi

python3 -B "$ROOT_DIR/offline/tests/validate_phase3_capture.py" \
    "$OUTPUT_DIR/phase3_bs_${MODE}" \
    "$OUTPUT_DIR/phase3_ue_${MODE}" \
    --duplex-mode "$MODE"
