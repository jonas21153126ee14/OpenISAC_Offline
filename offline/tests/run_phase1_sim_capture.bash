#!/usr/bin/env bash
# Run a bounded 256QAM ChannelSimulator + BS + UE Phase 1 capture test.
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
    echo "usage: $0 BUILD_DIR NEW_OUTPUT_DIR [RUN_SECONDS]" >&2
    exit 2
fi

BUILD_DIR="$(realpath "$1")"
OUTPUT_DIR="$(realpath -m "$2")"
RUN_SECONDS="${3:-60}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(realpath "$SCRIPT_DIR/../..")"
export OPENISAC_ASSET_DIR="$ROOT_DIR"

if [[ -e "$OUTPUT_DIR" ]]; then
    echo "refusing to reuse Phase 1 output directory: $OUTPUT_DIR" >&2
    exit 2
fi
mkdir "$OUTPUT_DIR"
LOG_DIR="$BUILD_DIR/run/phase1"
mkdir -p "$LOG_DIR"

cp "$ROOT_DIR/config/BS_Sim_Record.yaml" "$BUILD_DIR/BS.yaml"
cp "$ROOT_DIR/config/UE_Sim_Record.yaml" "$BUILD_DIR/UE.yaml"

# Enable an identical, full-band 256QAM static plan in the temporary copies.
sed -i '/^power_control:/,/^# ===== Downlink =====/ s/^  enabled: false.*$/  enabled: true\n  plan_id: 1001\n  activation_frame: 0\n  default_constellation: 256QAM\n  default_power_linear: 1.0\n  minimum_average_rate: 0.0\n  ber_threshold: 1.0e-4\n  coherent_symbols: 16/' "$BUILD_DIR/BS.yaml" "$BUILD_DIR/UE.yaml"

sed -i -e 's/sample_rate: 50000000/sample_rate: 10000000/' -e 's/bandwidth: 50000000/bandwidth: 10000000/' -e 's/cfo_hz: 5000.0/cfo_hz: 0.0/' -e 's/predictive_delay: true/predictive_delay: false/' -e 's/enable_sensing_rx: true/enable_sensing_rx: false/' -e 's/rx_channel_count: 4/rx_channel_count: 0/' -e "/^offline_recorder:/,\$ s#output_dir: ./data/sim_record_run001#output_dir: $OUTPUT_DIR#" -e '/^offline_recorder:/,$ s/profile: isac_full/profile: communication_minimal/' -e '/^offline_recorder:/,$ s/queue_capacity_frames: 256/queue_capacity_frames: 64/' -e '/^offline_recorder:/,$ s/max_frames: 100/max_frames: 10/' "$BUILD_DIR/BS.yaml" "$BUILD_DIR/UE.yaml"
sed -i -e 's/dataset_id: sim_record_run001_bs/dataset_id: openisac_bs_phase1/' "$BUILD_DIR/BS.yaml"
# Initial acquisition still runs with software_sync disabled.  Disabling only
# the post-acquisition tracking keeps this modem capture deterministic while
# the simulator has zero CFO/SRO and a static channel.
sed -i \
    -e 's/dataset_id: sim_record_run001_ue/dataset_id: openisac_ue_phase1/' \
    -e 's/software_sync: true/software_sync: false/' \
    -e 's/demod_worker_cpu_cores: \[\]/demod_worker_cpu_cores: [-1, -1, -1, -1]/' \
    -e 's/ldpc_worker_cpu_cores: \[\]/ldpc_worker_cpu_cores: [-1, -1]/' \
    "$BUILD_DIR/UE.yaml"
sed -i -e '/^offline_recorder:/,$ s/max_frames: 10/max_frames: 20/' "$BUILD_DIR/BS.yaml"

sim_pid=""
ue_pid=""
bs_pid=""
udp_pid=""

stop_processes() {
    local pid
    for pid in "$bs_pid" "$ue_pid"; do
        if [[ -n "$pid" ]]; then
            kill -INT "$pid" 2>/dev/null || true
        fi
    done
    for _ in $(seq 1 30); do
        local any_alive=false
        for pid in "$bs_pid" "$ue_pid"; do
            if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
                any_alive=true
            fi
        done
        if [[ "$any_alive" == false ]]; then
            break
        fi
        sleep 1
    done
    for pid in "$bs_pid" "$ue_pid"; do
        if [[ -n "$pid" ]]; then
            kill -TERM "$pid" 2>/dev/null || true
        fi
    done
    sleep 2
    for pid in "$bs_pid" "$ue_pid"; do
        if [[ -n "$pid" ]]; then
            kill -KILL "$pid" 2>/dev/null || true
        fi
    done
    if [[ -n "$udp_pid" ]]; then
        kill -TERM "$udp_pid" 2>/dev/null || true
    fi
    if [[ -z "$sim_pid" ]]; then
        return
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

cd "$BUILD_DIR"
stdbuf -oL -eL ./ChannelSimulator BS.yaml >"$LOG_DIR/phase1_sim.log" 2>&1 &
sim_pid=$!
for _ in $(seq 1 20); do
    if grep -q 'Shared memory ready' "$LOG_DIR/phase1_sim.log"; then
        break
    fi
    if ! kill -0 "$sim_pid" 2>/dev/null; then
        echo "ChannelSimulator exited before readiness; inspect $LOG_DIR/phase1_sim.log" >&2
        exit 1
    fi
    sleep 1
done
if ! grep -q 'Shared memory ready' "$LOG_DIR/phase1_sim.log"; then
    echo "timed out waiting for ChannelSimulator readiness" >&2
    exit 1
fi

stdbuf -oL -eL ./UE >"$LOG_DIR/phase1_ue.log" 2>&1 &
ue_pid=$!
sleep 1
stdbuf -oL -eL ./BS >"$LOG_DIR/phase1_bs.log" 2>&1 &
bs_pid=$!

udp_ready=false
for _ in $(seq 1 120); do
    if ss -H -lun | grep -q ':50000 '; then
        udp_ready=true
        break
    fi
    if ! kill -0 "$bs_pid" 2>/dev/null; then
        echo "BS exited before binding UDP port 50000; inspect $LOG_DIR/phase1_bs.log" >&2
        exit 1
    fi
    sleep 0.25
done
if [[ "$udp_ready" != true ]]; then
    echo "timed out waiting for BS UDP port 50000" >&2
    exit 1
fi

receiver_ready=false
for _ in $(seq 1 90); do
    if grep -q 'receiver state NORMAL' "$LOG_DIR/phase1_ue.log"; then
        receiver_ready=true
        break
    fi
    if ! kill -0 "$ue_pid" 2>/dev/null || ! kill -0 "$bs_pid" 2>/dev/null; then
        echo "BS or UE exited before receiver readiness; inspect $LOG_DIR/phase1_*.log" >&2
        exit 1
    fi
    sleep 1
done
if [[ "$receiver_ready" != true ]]; then
    echo "timed out waiting for UE receiver state NORMAL" >&2
    exit 1
fi

python3 -B "$ROOT_DIR/offline/tests/send_udp_payloads.py" --port 50000 --duration "$((RUN_SECONDS + 3))" --interval 0.005 --payload-bytes 256 >"$LOG_DIR/phase1_udp.log" 2>&1 &
udp_pid=$!

capture_complete=false
for _ in $(seq 1 "$RUN_SECONDS"); do
    bs_frames=0
    ue_frames=0
    bs_frame_dir="$OUTPUT_DIR/openisac_bs_phase1/nodes/bs0/roles/bs_downlink_tx/frames"
    ue_frame_dir="$OUTPUT_DIR/openisac_ue_phase1/nodes/ue0/roles/ue_downlink_rx/frames"
    if [[ -d "$bs_frame_dir" ]]; then
        bs_frames=$(find "$bs_frame_dir" -mindepth 1 -maxdepth 1 -type d | wc -l)
    fi
    if [[ -d "$ue_frame_dir" ]]; then
        ue_frames=$(find "$ue_frame_dir" -mindepth 1 -maxdepth 1 -type d | wc -l)
    fi
    if (( bs_frames >= 20 && ue_frames >= 10 )); then
        capture_complete=true
        break
    fi
    if ! kill -0 "$bs_pid" 2>/dev/null || ! kill -0 "$ue_pid" 2>/dev/null; then
        echo "BS or UE exited before Phase 1 capture completed" >&2
        exit 1
    fi
    sleep 1
done
if [[ "$capture_complete" != true ]]; then
    echo "timed out waiting for BS=20 and UE=10 committed Phase 1 frames" >&2
    exit 1
fi

stop_processes
wait "$bs_pid" 2>/dev/null || true
wait "$ue_pid" 2>/dev/null || true
wait "$udp_pid" 2>/dev/null || true
wait "$sim_pid" 2>/dev/null || true
trap - EXIT INT TERM

if grep -q '\[ERROR\]' "$LOG_DIR/phase1_bs.log" "$LOG_DIR/phase1_ue.log" "$LOG_DIR/phase1_sim.log"; then
    echo "Phase 1 simulation emitted an error; inspect $LOG_DIR/phase1_*.log" >&2
    exit 1
fi

python3 -B "$ROOT_DIR/offline/tests/validate_phase1_capture.py" "$OUTPUT_DIR/openisac_bs_phase1" "$OUTPUT_DIR/openisac_ue_phase1" --expected-bs-frames 20 --expected-ue-frames 10
