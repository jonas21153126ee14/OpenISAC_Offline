#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 5 ]]; then
    echo "usage: $0 ROOT PROFILE SNR_DB OUTPUT_ROOT RUN_SECONDS [idle|udp] [CONFIG_OPTIONS...]" >&2
    exit 2
fi

ROOT="$(realpath "$1")"
PROFILE="$2"
SNR_DB="$3"
OUTPUT_ROOT="$(realpath -m "$4")"
RUN_SECONDS="$5"
TRAFFIC_MODE="${6:-idle}"
if [[ "$TRAFFIC_MODE" != "idle" && "$TRAFFIC_MODE" != "udp" ]]; then
    echo "traffic mode must be idle or udp" >&2
    exit 2
fi
BUILD="$ROOT/build"
CONFIG_DIR="$OUTPUT_ROOT/config"
RECORDING="$OUTPUT_ROOT/recordings"
LOG_DIR="$OUTPUT_ROOT/logs"

mkdir -p "$CONFIG_DIR" "$RECORDING" "$LOG_DIR"
python3 -B "$ROOT/scripts/configure_standalone_monostatic_sim.py" \
    --bs-template "$ROOT/config/BS_Sim_Record.yaml" \
    --bs-output "$CONFIG_DIR/BS.yaml" \
    --recording "$RECORDING" \
    --channel-profile "$PROFILE" \
    --snr-db "$SNR_DB" \
    --activation-lead-frames 256 \
    --record-start-frame 300 \
    --max-frames 120 "${@:7}"

BS_DATASET="$(python3 -c 'import sys,yaml; print(yaml.safe_load(open(sys.argv[1]))["offline_recorder"]["dataset_id"])' "$CONFIG_DIR/BS.yaml")"
BS_ROOT="$RECORDING/$BS_DATASET"

if pgrep -u "$USER" -f "$BUILD/(BS|UE|ChannelSimulator)" >/dev/null; then
    echo "OpenISAC process already running" >&2
    exit 2
fi

sim_pid=""; bs_pid=""; dl_pid=""
stop_all() {
    [[ -n "$bs_pid" ]] && kill -INT "$bs_pid" 2>/dev/null || true
    for _ in $(seq 1 40); do
        [[ -z "$bs_pid" ]] || ! kill -0 "$bs_pid" 2>/dev/null && break
        sleep 0.25
    done
    for pid in "$dl_pid" "$bs_pid" "$sim_pid"; do
        [[ -n "$pid" ]] && kill -TERM "$pid" 2>/dev/null || true
    done
}
trap stop_all EXIT INT TERM

export OPENISAC_ASSET_DIR="$ROOT"
cd "$CONFIG_DIR"
"$BUILD/ChannelSimulator" BS.yaml >"$LOG_DIR/simulator.log" 2>&1 & sim_pid=$!
sleep 2
"$BUILD/BS" >"$LOG_DIR/bs.log" 2>&1 & bs_pid=$!

staged=false
for _ in $(seq 1 360); do
    if [[ -f "$BS_ROOT/events.jsonl" ]] &&
       grep -q 'power_control_plan_staged_local' "$BS_ROOT/events.jsonl"; then
        staged=true
        break
    fi
    kill -0 "$bs_pid" 2>/dev/null || break
    sleep 0.25
done
if [[ "$staged" != true ]]; then
    echo "local plan staging timeout" >&2
    exit 1
fi

if [[ "$TRAFFIC_MODE" == "udp" ]]; then
    python3 -B "$ROOT/scripts/udp_sender.py" \
        --port 50000 --duration "$RUN_SECONDS" --interval 0.02 \
        >"$LOG_DIR/downlink_udp.log" 2>&1 & dl_pid=$!
fi

activated=false
for _ in $(seq 1 240); do
    if grep -q 'power_control_plan_activated_bs' "$BS_ROOT/events.jsonl"; then
        activated=true
        break
    fi
    kill -0 "$bs_pid" 2>/dev/null || break
    sleep 0.25
done
if [[ "$activated" != true ]]; then
    echo "local plan activation timeout" >&2
    exit 1
fi

if [[ "$TRAFFIC_MODE" == "udp" ]]; then
    wait "$dl_pid"; dl_pid=""
else
    sleep "$RUN_SECONDS"
fi
sleep 0.25
stop_all
trap - EXIT INT TERM
wait "$bs_pid" 2>/dev/null || true
wait "$sim_pid" 2>/dev/null || true

record_count=0
[[ -f "$BS_ROOT/index.jsonl" ]] && record_count=$(wc -l <"$BS_ROOT/index.jsonl")
echo "mode=standalone traffic=$TRAFFIC_MODE dataset=$BS_ROOT records=$record_count"
