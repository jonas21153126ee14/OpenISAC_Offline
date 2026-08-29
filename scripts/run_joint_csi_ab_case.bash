#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 6 ]]; then
    echo "usage: $0 ROOT SOURCE PROFILE SNR_DB OUTPUT_ROOT RUN_SECONDS" >&2
    exit 2
fi

ROOT="$(realpath "$1")"
SOURCE="$2"
PROFILE="$3"
SNR_DB="$4"
OUTPUT_ROOT="$(realpath -m "$5")"
RUN_SECONDS="$6"
BUILD="$ROOT/build"
CONFIG_DIR="$OUTPUT_ROOT/config_$SOURCE"
RECORDING="$OUTPUT_ROOT/recordings_$SOURCE"
LOG_DIR="$OUTPUT_ROOT/logs_$SOURCE"
TOKEN="${PROFILE}_snr${SNR_DB}_${SOURCE}"
BS_ROOT="$RECORDING/${TOKEN}_bs"
UE_ROOT="$RECORDING/${TOKEN}_ue"

mkdir -p "$CONFIG_DIR" "$RECORDING" "$LOG_DIR"
python3 -B "$ROOT/scripts/configure_power_control_isac_sim.py" \
    --bs-template "$ROOT/config/BS_Sim_Record.yaml" \
    --ue-template "$ROOT/config/UE_Sim_Record.yaml" \
    --bs-output "$CONFIG_DIR/BS.yaml" \
    --ue-output "$CONFIG_DIR/UE.yaml" \
    --recording "$RECORDING" \
    --channel-profile "$PROFILE" \
    --snr-db "$SNR_DB" \
    --capture-mode isac \
    --minimum-average-rate 4.5 \
    --sensing-csi-source "$SOURCE" \
    --activation-lead-frames 256 \
    --sensing-symbol-stride 2 \
    --record-start-frame 0 \
    --bs-frame-stride 1 \
    --ue-frame-stride 1 \
    --bs-max-frames 120 \
    --ue-max-frames 120

if pgrep -u "$USER" -f "$BUILD/(BS|UE|ChannelSimulator)" >/dev/null; then
    echo "OpenISAC process already running" >&2
    exit 2
fi

sim_pid=""; ue_pid=""; bs_pid=""; dl_pid=""; ul_pid=""
stop_all() {
    [[ -n "$bs_pid" ]] && kill -INT "$bs_pid" 2>/dev/null || true
    [[ -n "$ue_pid" ]] && kill -INT "$ue_pid" 2>/dev/null || true
    for _ in $(seq 1 40); do
        local alive=false
        [[ -n "$bs_pid" ]] && kill -0 "$bs_pid" 2>/dev/null && alive=true
        [[ -n "$ue_pid" ]] && kill -0 "$ue_pid" 2>/dev/null && alive=true
        [[ "$alive" == false ]] && break
        sleep 0.25
    done
    for pid in "$dl_pid" "$ul_pid" "$bs_pid" "$ue_pid" "$sim_pid"; do
        [[ -n "$pid" ]] && kill -TERM "$pid" 2>/dev/null || true
    done
}
trap stop_all EXIT INT TERM

export OPENISAC_ASSET_DIR="$ROOT"
cd "$CONFIG_DIR"
"$BUILD/ChannelSimulator" BS.yaml >"$LOG_DIR/simulator.log" 2>&1 & sim_pid=$!
sleep 2
"$BUILD/UE" >"$LOG_DIR/ue.log" 2>&1 & ue_pid=$!
sleep 0.5
"$BUILD/BS" >"$LOG_DIR/bs.log" 2>&1 & bs_pid=$!

acknowledged=false
for _ in $(seq 1 360); do
    if [[ -f "$BS_ROOT/events.jsonl" ]] &&
       grep -q 'power_control_plan_acknowledged' "$BS_ROOT/events.jsonl"; then
        acknowledged=true
        break
    fi
    kill -0 "$bs_pid" 2>/dev/null && kill -0 "$ue_pid" 2>/dev/null || break
    sleep 0.25
done
if [[ "$acknowledged" != true ]]; then
    echo "plan acknowledgement timeout" >&2
    exit 1
fi

python3 -B "$ROOT/scripts/udp_sender.py" \
    --port 50000 --duration "$RUN_SECONDS" --interval 0.02 \
    >"$LOG_DIR/downlink_udp.log" 2>&1 & dl_pid=$!
python3 -B "$ROOT/scripts/udp_sender.py" \
    --port 50002 --duration "$RUN_SECONDS" --interval 0.02 \
    >"$LOG_DIR/uplink_udp.log" 2>&1 & ul_pid=$!

activated=false
for _ in $(seq 1 240); do
    if [[ -f "$BS_ROOT/events.jsonl" && -f "$UE_ROOT/events.jsonl" ]] &&
       grep -q 'power_control_plan_activated_bs' "$BS_ROOT/events.jsonl" &&
       grep -q 'power_control_plan_activated_ue' "$UE_ROOT/events.jsonl"; then
        activated=true
        break
    fi
    kill -0 "$bs_pid" 2>/dev/null && kill -0 "$ue_pid" 2>/dev/null || break
    sleep 0.25
done
if [[ "$activated" != true ]]; then
    echo "plan activation timeout" >&2
    exit 1
fi
wait "$dl_pid"; dl_pid=""
wait "$ul_pid"; ul_pid=""
sleep 2

stop_all
trap - EXIT INT TERM
wait "$bs_pid" 2>/dev/null || true
wait "$ue_pid" 2>/dev/null || true
wait "$sim_pid" 2>/dev/null || true

bs_count=0; ue_count=0
[[ -f "$BS_ROOT/index.jsonl" ]] && bs_count=$(wc -l <"$BS_ROOT/index.jsonl")
[[ -f "$UE_ROOT/index.jsonl" ]] && ue_count=$(wc -l <"$UE_ROOT/index.jsonl")
echo "source=$SOURCE bs_records=$bs_count ue_records=$ue_count"
