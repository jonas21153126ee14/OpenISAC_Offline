#!/usr/bin/env bash
# Run a bounded ChannelSimulator + BS + UE Phase 2 capture acceptance test.
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
    echo "usage: $0 BUILD_DIR NEW_OUTPUT_DIR [RUN_SECONDS]" >&2
    exit 2
fi

BUILD_DIR="$(realpath "$1")"
OUTPUT_DIR="$(realpath -m "$2")"
RUN_SECONDS="${3:-4}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(realpath "$SCRIPT_DIR/../..")"
export OPENISAC_ASSET_DIR="$ROOT_DIR"

if [[ -e "$OUTPUT_DIR" ]]; then
    echo "refusing to reuse Phase 2 output directory: $OUTPUT_DIR" >&2
    exit 2
fi
mkdir "$OUTPUT_DIR"
LOG_DIR="$BUILD_DIR/run/phase2"
mkdir -p "$LOG_DIR"

cp "$ROOT_DIR/config/BS_Sim_Record.yaml" "$BUILD_DIR/BS.yaml"
cp "$ROOT_DIR/config/UE_Sim_Record.yaml" "$BUILD_DIR/UE.yaml"
sed -i \
    -e "/^offline_recorder:/,\$ s#output_dir: ./data/sim_record_run001#output_dir: $OUTPUT_DIR#" \
    -e '/^offline_recorder:/,$ s/profile: isac_full/profile: sensing_full/' \
    -e '/^offline_recorder:/,$ s/queue_capacity_frames: 256/queue_capacity_frames: 64/' \
    -e '/^offline_recorder:/,$ s/start_trigger: first_payload/start_trigger: immediate/' \
    -e '/^offline_recorder:/,$ s/max_frames: 100/max_frames: 24/' \
    "$BUILD_DIR/BS.yaml" "$BUILD_DIR/UE.yaml"
sed -i \
    -e 's/dataset_id: sim_record_run001_bs/dataset_id: openisac_bs_sim/' \
    "$BUILD_DIR/BS.yaml"
sed -i \
    -e 's/dataset_id: sim_record_run001_ue/dataset_id: openisac_ue_sim/' \
    "$BUILD_DIR/UE.yaml"

cd "$BUILD_DIR"
./ChannelSimulator BS.yaml >"$LOG_DIR/phase2_sim.log" 2>&1 &
sim_pid=$!
sleep 2
./UE >"$LOG_DIR/phase2_ue.log" 2>&1 &
ue_pid=$!
sleep 1
./BS >"$LOG_DIR/phase2_bs.log" 2>&1 &
bs_pid=$!

stop_processes() {
    # Keep the simulator rings alive while BS/UE join their radio and sensing
    # threads and drain recorder queues. Removing SHM first can strand a client
    # in backend teardown and leave dataset.json at status=recording.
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
wait "$sim_pid" 2>/dev/null || true
trap - EXIT INT TERM

if grep -q '\[ERROR\]' "$LOG_DIR/phase2_bs.log" "$LOG_DIR/phase2_ue.log" "$LOG_DIR/phase2_sim.log"; then
    echo "Phase 2 simulation emitted an error; inspect $LOG_DIR/phase2_*.log" >&2
    exit 1
fi

python3 -B "$ROOT_DIR/offline/tests/validate_phase2_capture.py" \
    "$OUTPUT_DIR/openisac_bs_sim" \
    "$OUTPUT_DIR/openisac_ue_sim"
