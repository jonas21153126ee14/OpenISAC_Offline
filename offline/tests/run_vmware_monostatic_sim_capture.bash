#!/usr/bin/env bash
# Run a bounded VMware/Linux ChannelSimulator + BS-only monostatic capture test.
set -euo pipefail

if [[ $# -lt 2 || $# -gt 4 ]]; then
    echo "usage: $0 BUILD_DIR NEW_OUTPUT_DIR [RUN_SECONDS] [MAX_FRAMES]" >&2
    exit 2
fi

BUILD_DIR="$(realpath "$1")"
OUTPUT_DIR="$(realpath -m "$2")"
RUN_SECONDS="${3:-6}"
MAX_FRAMES="${4:-24}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(realpath "$SCRIPT_DIR/../..")"
DATASET_ID="vmware_bs_monostatic_sim"
export OPENISAC_ASSET_DIR="$ROOT_DIR"

for executable in ChannelSimulator BS; do
    if [[ ! -x "$BUILD_DIR/$executable" ]]; then
        echo "missing executable: $BUILD_DIR/$executable" >&2
        exit 2
    fi
done
if [[ -e "$OUTPUT_DIR" ]]; then
    echo "refusing to reuse monostatic output directory: $OUTPUT_DIR" >&2
    exit 2
fi
mkdir "$OUTPUT_DIR"
RUNTIME_DIR="$OUTPUT_DIR/runtime"
mkdir "$RUNTIME_DIR"
LOG_DIR="$BUILD_DIR/run/vmware_monostatic"
mkdir -p "$LOG_DIR"

# Build a runtime-only BS configuration for one simulated station and one
# monostatic receive channel. No UE process or UE shared-memory rings are used.
python3 -B "$ROOT_DIR/offline/tests/prepare_vmware_monostatic_config.py" \
    "$ROOT_DIR/config/BS_Sim_Record.yaml" \
    "$RUNTIME_DIR/BS.yaml" \
    "$OUTPUT_DIR" \
    "$DATASET_ID" \
    --max-frames "$MAX_FRAMES"

cd "$RUNTIME_DIR"
"$BUILD_DIR/ChannelSimulator" BS.yaml >"$LOG_DIR/vmware_monostatic_sim.log" 2>&1 &
sim_pid=$!
sleep 2
"$BUILD_DIR/BS" >"$LOG_DIR/vmware_monostatic_bs.log" 2>&1 &
bs_pid=$!

stop_processes() {
    # Keep the simulator rings alive while BS joins sensing threads and flushes
    # the recorder; stopping the hub first can leave status=recording.
    kill -INT "$bs_pid" 2>/dev/null || true
    for _ in $(seq 1 30); do
        if ! kill -0 "$bs_pid" 2>/dev/null; then
            break
        fi
        sleep 1
    done
    kill -TERM "$bs_pid" 2>/dev/null || true
    sleep 1
    kill -KILL "$bs_pid" 2>/dev/null || true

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
wait "$sim_pid" 2>/dev/null || true
trap - EXIT INT TERM

if grep -q '\[ERROR\]' "$LOG_DIR/vmware_monostatic_bs.log" "$LOG_DIR/vmware_monostatic_sim.log"; then
    echo "VMware monostatic simulation emitted an error; inspect $LOG_DIR/vmware_monostatic_*.log" >&2
    exit 1
fi

DATASET="$OUTPUT_DIR/$DATASET_ID"
python3 -B "$ROOT_DIR/offline/tests/validate_phase2_capture.py" "$DATASET"
python3 -B "$ROOT_DIR/scripts/analyze_sensing_recording.py" \
    "$DATASET" \
    --output "$OUTPUT_DIR/analysis/sensing" \
    --mode monostatic \
    --no-plots \
    --no-videos

python3 -B - "$OUTPUT_DIR/analysis/sensing/sensing_report.json" <<'PY'
import json
import sys
from pathlib import Path

report = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
bs = json.loads(Path(report["node_reports"]["bs"]).read_text(encoding="utf-8"))
assert report["health_ok"], report["anomalies"]
assert bs["processed_batches"] > 0, bs
assert "ue" not in report["node_reports"], report["node_reports"]
assert all(role.startswith("bs_monostatic_rx_ch") for role in bs["roles"]), bs["roles"]
assert not any(item["code"] == "missing_side_sensing" for item in report["anomalies"])
print(json.dumps({
    "health_ok": report["health_ok"],
    "bs_processed_batches": bs["processed_batches"],
    "roles": bs["roles"],
}, indent=2))
PY
