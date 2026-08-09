#!/usr/bin/env bash
# Run a bounded ChannelSimulator + BS + UE Phase 1 communication capture test.
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
    echo "usage: $0 BUILD_DIR NEW_OUTPUT_DIR [RUN_SECONDS]" >&2
    exit 2
fi

BUILD_DIR="$(realpath "$1")"
OUTPUT_DIR="$(realpath -m "$2")"
RUN_SECONDS="${3:-6}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(realpath "$SCRIPT_DIR/../..")"
export OPENISAC_ASSET_DIR="$ROOT_DIR"

if [[ -e "$OUTPUT_DIR" ]]; then
    echo "refusing to reuse Phase 1 output directory: $OUTPUT_DIR" >&2
    exit 2
fi
mkdir "$OUTPUT_DIR"

cp "$ROOT_DIR/config/BS_Sim_Record.yaml" "$BUILD_DIR/BS.yaml"
cp "$ROOT_DIR/config/UE_Sim_Record.yaml" "$BUILD_DIR/UE.yaml"
sed -i \
    -e 's/cfo_hz: 5000.0/cfo_hz: 0.0/' \
    -e 's/predictive_delay: true/predictive_delay: false/' \
    -e 's/enable_sensing_rx: true/enable_sensing_rx: false/' \
    -e 's/rx_channel_count: 4/rx_channel_count: 0/' \
    -e 's/modules: {}/modules: {mod_profiling: info, mod_ldpc_profiling: info}/' \
    -e "/^offline_recorder:/,\$ s#output_dir: ./data/sim_record_run001#output_dir: $OUTPUT_DIR#" \
    -e '/^offline_recorder:/,$ s/profile: isac_full/profile: communication_full/' \
    -e '/^offline_recorder:/,$ s/queue_capacity_frames: 256/queue_capacity_frames: 64/' \
    -e '/^offline_recorder:/,$ s/max_frames: 100/max_frames: 10/' \
    "$BUILD_DIR/BS.yaml" "$BUILD_DIR/UE.yaml"
sed -i \
    -e 's/dataset_id: sim_record_run001_bs/dataset_id: openisac_bs_sim/' \
    "$BUILD_DIR/BS.yaml"
sed -i \
    -e 's/dataset_id: sim_record_run001_ue/dataset_id: openisac_ue_sim/' \
    "$BUILD_DIR/UE.yaml"

cd "$BUILD_DIR"
./ChannelSimulator BS.yaml >phase1_sim.log 2>&1 &
sim_pid=$!
sleep 2
./UE >phase1_ue.log 2>&1 &
ue_pid=$!
sleep 1
./BS >phase1_bs.log 2>&1 &
bs_pid=$!
udp_pid=""

stop_processes() {
    # Keep the simulator rings alive while both radio applications flush their
    # recorder queues and finalize dataset.json/recorder_stats.json.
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
    if [[ -n "${udp_pid:-}" ]]; then
        kill -TERM "$udp_pid" 2>/dev/null || true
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

# BSEngine constructs the LDPC codec before its UDP worker binds.  A Release
# build can initialize at a very different speed from a Debug build, so do not
# start (and potentially finish) the bounded sender before port 50000 exists.
udp_ready=false
for _ in $(seq 1 120); do
    if ss -H -lun | grep -q ':50000 '; then
        udp_ready=true
        break
    fi
    if ! kill -0 "$bs_pid" 2>/dev/null; then
        echo "BS exited before binding UDP port 50000; inspect phase1_bs.log" >&2
        exit 1
    fi
    sleep 0.25
done
if [[ "$udp_ready" != true ]]; then
    echo "timed out waiting for BS UDP port 50000; inspect phase1_bs.log" >&2
    exit 1
fi

python3 -B "$ROOT_DIR/offline/tests/send_udp_payloads.py" \
    --port 50000 \
    --duration "$((RUN_SECONDS + 3))" \
    --interval 0.001 \
    --payload-bytes 1024 \
    >phase1_udp.log 2>&1 &
udp_pid=$!

sleep "$RUN_SECONDS"
stop_processes
wait "$bs_pid" 2>/dev/null || true
wait "$ue_pid" 2>/dev/null || true
if [[ -n "${udp_pid:-}" ]]; then
    wait "$udp_pid" 2>/dev/null || true
fi
wait "$sim_pid" 2>/dev/null || true
trap - EXIT INT TERM

if grep -q '\[ERROR\]' phase1_bs.log phase1_ue.log phase1_sim.log; then
    echo "Phase 1 simulation emitted an error; inspect phase1_*.log" >&2
    exit 1
fi

python3 -B "$ROOT_DIR/offline/tests/validate_phase1_capture.py" \
    "$OUTPUT_DIR/openisac_bs_sim" \
    "$OUTPUT_DIR/openisac_ue_sim" \
    --expected-frames 10
