#!/usr/bin/env bash
# Run one bounded, strict, four-path ISAC recording scenario.
set -euo pipefail

if [[ $# -lt 9 || $# -gt 12 ]]; then
    echo "usage: $0 BUILD_DIR NEW_OUTPUT_DIR SCENARIO_NAME bs-first|ue-first START_GAP_S SNR_DB CFO_HZ FIRST_TARGET_RANGE_M RUN_SECONDS [CAPTURE_FRAMES] [MIN_MATCHED_FRAMES] [strict|allow-anomalies]" >&2
    exit 2
fi

BUILD_DIR="$(realpath "$1")"
OUTPUT_DIR="$(realpath -m "$2")"
SCENARIO="$3"
START_ORDER="$4"
START_GAP_S="$5"
SNR_DB="$6"
CFO_HZ="$7"
FIRST_TARGET_RANGE_M="$8"
RUN_SECONDS="$9"
CAPTURE_FRAMES="${10:-6}"
MIN_MATCHED_FRAMES="${11:-1}"
ANALYSIS_POLICY="${12:-strict}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(realpath "$SCRIPT_DIR/../..")"

if [[ "$START_ORDER" != "bs-first" && "$START_ORDER" != "ue-first" ]]; then
    echo "start order must be bs-first or ue-first" >&2
    exit 2
fi
if ! [[ "$CAPTURE_FRAMES" =~ ^[1-9][0-9]*$ ]] ||
   ! [[ "$MIN_MATCHED_FRAMES" =~ ^[1-9][0-9]*$ ]]; then
    echo "CAPTURE_FRAMES and MIN_MATCHED_FRAMES must be positive integers" >&2
    exit 2
fi
if (( MIN_MATCHED_FRAMES > CAPTURE_FRAMES )); then
    echo "MIN_MATCHED_FRAMES cannot exceed CAPTURE_FRAMES" >&2
    exit 2
fi
if [[ "$ANALYSIS_POLICY" != "strict" && "$ANALYSIS_POLICY" != "allow-anomalies" ]]; then
    echo "analysis policy must be strict or allow-anomalies" >&2
    exit 2
fi
if [[ -e "$OUTPUT_DIR" ]]; then
    echo "refusing to reuse scenario output: $OUTPUT_DIR" >&2
    exit 2
fi
for executable in ChannelSimulator BS UE; do
    if [[ ! -x "$BUILD_DIR/$executable" ]]; then
        echo "missing executable: $BUILD_DIR/$executable" >&2
        exit 2
    fi
done

mkdir -p "$OUTPUT_DIR/runtime" "$OUTPUT_DIR/runtime_logs" "$OUTPUT_DIR/data"
cp "$ROOT_DIR/config/BS_Sim_Record.yaml" "$OUTPUT_DIR/runtime/BS.yaml"
cp "$ROOT_DIR/config/UE_Sim_Record.yaml" "$OUTPUT_DIR/runtime/UE.yaml"

SESSION="oisac_regression_${SCENARIO}_$$"
BS_DATASET="${SCENARIO}_bs"
UE_DATASET="${SCENARIO}_ue"
DATA_DIR="$OUTPUT_DIR/data"
QUEUE_CAPACITY_FRAMES=$((CAPTURE_FRAMES + 64))
if (( QUEUE_CAPACITY_FRAMES < 256 )); then
    QUEUE_CAPACITY_FRAMES=256
fi
# DL and sensing are normalized by target_snr_db. Uplink intentionally avoids
# per-chunk normalization because its TDD frame contains zero padding, so set
# the common AWGN floor from the -30 dB direct communication tap as well.
NOISE_POWER_DBFS="$(awk -v snr="$SNR_DB" 'BEGIN { printf "%.6f", -30.0 - snr }')"

sed -i \
    -e "s/session: oisac_sim/session: $SESSION/" \
    -e "s/target_snr_db: 40.0/target_snr_db: $SNR_DB/" \
    -e "s/noise_power_dbfs: -70.0/noise_power_dbfs: $NOISE_POWER_DBFS/" \
    -e "s/cfo_hz: 5000.0/cfo_hz: $CFO_HZ/" \
    -e "0,/range_m: 30.0/s//range_m: $FIRST_TARGET_RANGE_M/" \
    -e "/bistatic_targets:/,/^$/ s/range_m: 30.0/range_m: $FIRST_TARGET_RANGE_M/" \
    -e 's/rx_channel_count: 4/rx_channel_count: 1/' \
    -e "s|output_dir: ./data/sim_record_run001|output_dir: $DATA_DIR|" \
    -e "s/dataset_id: sim_record_run001_bs/dataset_id: $BS_DATASET/" \
    -e "s/queue_capacity_frames: 256/queue_capacity_frames: $QUEUE_CAPACITY_FRAMES/" \
    -e "s/max_frames: 100/max_frames: $CAPTURE_FRAMES/" \
    -e 's/frame_stride: [0-9][0-9]*/frame_stride: 1/' \
    "$OUTPUT_DIR/runtime/BS.yaml"

sed -i \
    -e "s/session: oisac_sim/session: $SESSION/" \
    -e "s|output_dir: ./data/sim_record_run001|output_dir: $DATA_DIR|" \
    -e "s/dataset_id: sim_record_run001_ue/dataset_id: $UE_DATASET/" \
    -e "s/queue_capacity_frames: 256/queue_capacity_frames: $QUEUE_CAPACITY_FRAMES/" \
    -e "s/max_frames: 100/max_frames: $CAPTURE_FRAMES/" \
    -e 's/frame_stride: [0-9][0-9]*/frame_stride: 1/' \
    "$OUTPUT_DIR/runtime/UE.yaml"

jq -n \
    --arg scenario "$SCENARIO" \
    --arg start_order "$START_ORDER" \
    --arg analysis_policy "$ANALYSIS_POLICY" \
    --argjson start_gap_s "$START_GAP_S" \
    --argjson snr_db "$SNR_DB" \
    --argjson noise_power_dbfs "$NOISE_POWER_DBFS" \
    --argjson cfo_hz "$CFO_HZ" \
    --argjson moving_target_range_m "$FIRST_TARGET_RANGE_M" \
    --argjson run_seconds "$RUN_SECONDS" \
    --argjson capture_frames "$CAPTURE_FRAMES" \
    --argjson minimum_matched_frames "$MIN_MATCHED_FRAMES" \
    '{
        scenario: $scenario,
        start_order: $start_order,
        start_gap_s: $start_gap_s,
        snr_db: $snr_db,
        noise_power_dbfs: $noise_power_dbfs,
        cfo_hz: $cfo_hz,
        moving_target_range_m: $moving_target_range_m,
        run_seconds: $run_seconds,
        capture_frames: $capture_frames,
        minimum_matched_frames: $minimum_matched_frames,
        analysis_policy: $analysis_policy
    }' >"$OUTPUT_DIR/scenario_parameters.json"

python3 -B "$ROOT_DIR/scripts/preflight_recording.py" \
    "$OUTPUT_DIR/runtime/BS.yaml" \
    "$OUTPUT_DIR/runtime/UE.yaml" \
    --launch-dir "$OUTPUT_DIR/runtime" \
    --reserve-gib 0.20 \
    >"$OUTPUT_DIR/runtime_logs/preflight.log" 2>&1

sim_pid=""
bs_pid=""
ue_pid=""
dl_pid=""
ul_pid=""

stop_pid() {
    local signal="$1"
    local pid="$2"
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
        kill "-$signal" "$pid" 2>/dev/null || true
    fi
}

cleanup() {
    stop_pid INT "$ue_pid"
    stop_pid INT "$bs_pid"
    for _ in $(seq 1 30); do
        if ! { [[ -n "$ue_pid" ]] && kill -0 "$ue_pid" 2>/dev/null; } &&
           ! { [[ -n "$bs_pid" ]] && kill -0 "$bs_pid" 2>/dev/null; }; then
            break
        fi
        sleep 1
    done
    stop_pid TERM "$ue_pid"
    stop_pid TERM "$bs_pid"
    stop_pid TERM "$dl_pid"
    stop_pid TERM "$ul_pid"
    stop_pid INT "$sim_pid"
    for _ in $(seq 1 10); do
        if [[ -z "$sim_pid" ]] || ! kill -0 "$sim_pid" 2>/dev/null; then
            break
        fi
        sleep 1
    done
    stop_pid TERM "$sim_pid"
}
trap cleanup EXIT INT TERM

cd "$OUTPUT_DIR/runtime"
OPENISAC_ASSET_DIR="$ROOT_DIR" stdbuf -oL -eL "$BUILD_DIR/ChannelSimulator" BS.yaml \
    >"$OUTPUT_DIR/runtime_logs/channelsimulator.log" 2>&1 &
sim_pid=$!
for _ in $(seq 1 20); do
    if grep -q 'Shared memory ready' "$OUTPUT_DIR/runtime_logs/channelsimulator.log"; then
        break
    fi
    if ! kill -0 "$sim_pid" 2>/dev/null; then
        echo "ChannelSimulator exited before readiness" >&2
        exit 1
    fi
    sleep 1
done
grep -q 'Shared memory ready' "$OUTPUT_DIR/runtime_logs/channelsimulator.log"

start_bs() {
    OPENISAC_ASSET_DIR="$ROOT_DIR" stdbuf -oL -eL "$BUILD_DIR/BS" \
        >"$OUTPUT_DIR/runtime_logs/bs.log" 2>&1 &
    bs_pid=$!
}
start_ue() {
    OPENISAC_ASSET_DIR="$ROOT_DIR" stdbuf -oL -eL "$BUILD_DIR/UE" \
        >"$OUTPUT_DIR/runtime_logs/ue.log" 2>&1 &
    ue_pid=$!
}

if [[ "$START_ORDER" == "bs-first" ]]; then
    start_bs
    sleep "$START_GAP_S"
    start_ue
else
    start_ue
    sleep "$START_GAP_S"
    start_bs
fi

# Payload-triggered recording means traffic, not idle radio frames, defines the
# capture epoch. Wait for an explicit receiver state transition instead of
# guessing a fixed number of seconds; this also covers long process-start gaps.
for _ in $(seq 1 90); do
    if grep -q 'receiver state NORMAL' "$OUTPUT_DIR/runtime_logs/ue.log"; then
        break
    fi
    if ! kill -0 "$ue_pid" 2>/dev/null || ! kill -0 "$bs_pid" 2>/dev/null; then
        echo "BS or UE exited before receiver readiness" >&2
        exit 1
    fi
    sleep 1
done
if ! grep -q 'receiver state NORMAL' "$OUTPUT_DIR/runtime_logs/ue.log"; then
    echo "UE did not reach receiver state NORMAL within 90 seconds" >&2
    exit 1
fi
python3 -B "$ROOT_DIR/offline/tests/send_udp_payloads.py" \
    --host 127.0.0.1 --port 50000 --duration "$RUN_SECONDS" \
    --interval 0.001 --payload-bytes 256 \
    >"$OUTPUT_DIR/runtime_logs/downlink_sender.log" 2>&1 &
dl_pid=$!
python3 -B "$ROOT_DIR/offline/tests/send_udp_payloads.py" \
    --host 127.0.0.1 --port 50002 --duration "$RUN_SECONDS" \
    --interval 0.001 --payload-bytes 256 \
    >"$OUTPUT_DIR/runtime_logs/uplink_sender.log" 2>&1 &
ul_pid=$!
wait "$dl_pid"
dl_pid=""
wait "$ul_pid"
ul_pid=""
sleep 4

cleanup
wait "$ue_pid" || true
wait "$bs_pid" || true
wait "$sim_pid" || true
ue_pid=""
bs_pid=""
sim_pid=""
trap - EXIT INT TERM

for dataset in "$DATA_DIR/$BS_DATASET" "$DATA_DIR/$UE_DATASET"; do
    [[ "$(jq -r '.status' "$dataset/dataset.json")" == "complete" ]]
    jq -e '
        .frames_dropped_queue_full == 0 and
        .writer_failures == 0 and
        .events_dropped_queue_full == 0 and
        .frames_not_submitted == 0
    ' "$dataset/recorder_stats.json" >/dev/null
done

if grep -E '\[ERROR\]|seq mismatch|paired (TX|RX) queue full|writer failure' \
    "$OUTPUT_DIR/runtime_logs/channelsimulator.log" \
    "$OUTPUT_DIR/runtime_logs/bs.log" \
    "$OUTPUT_DIR/runtime_logs/ue.log"; then
    echo "runtime log contains a known error" >&2
    exit 1
fi

ANALYSIS_EXTRA_ARGS=()
if [[ "$ANALYSIS_POLICY" == "allow-anomalies" ]]; then
    ANALYSIS_EXTRA_ARGS+=(--allow-anomalies)
fi
python3 -B "$ROOT_DIR/scripts/analyze_communication_recording.py" \
    "$DATA_DIR" --output "$OUTPUT_DIR/analysis/communication" \
    --no-open-plots "${ANALYSIS_EXTRA_ARGS[@]}"
python3 -B "$ROOT_DIR/scripts/analyze_sensing_recording.py" \
    "$DATA_DIR" --output "$OUTPUT_DIR/analysis/sensing" \
    --no-open-plots --max-plots 4 "${ANALYSIS_EXTRA_ARGS[@]}"

COMMUNICATION_REPORT="$OUTPUT_DIR/analysis/communication/communication_report.json"
DL_MATCHED_FRAMES="$(jq -r '.links.downlink.matched_frames' "$COMMUNICATION_REPORT")"
UL_MATCHED_FRAMES="$(jq -r '.links.uplink.matched_frames' "$COMMUNICATION_REPORT")"
if (( DL_MATCHED_FRAMES < MIN_MATCHED_FRAMES || UL_MATCHED_FRAMES < MIN_MATCHED_FRAMES )); then
    echo "matched frame requirement failed: DL=$DL_MATCHED_FRAMES UL=$UL_MATCHED_FRAMES required=$MIN_MATCHED_FRAMES" >&2
    exit 1
fi
echo "matched_frames: DL=$DL_MATCHED_FRAMES UL=$UL_MATCHED_FRAMES required>=$MIN_MATCHED_FRAMES"

if [[ "$ANALYSIS_POLICY" == "strict" ]]; then
    python3 -B "$ROOT_DIR/scripts/verify_analysis_scenarios.py" \
        "$DATA_DIR" --output-root "$OUTPUT_DIR/strict_verification"
fi

echo "scenario_passed=$SCENARIO"
echo "four_reports=$OUTPUT_DIR/analysis/communication/{bs,ue}_communication_report.json,$OUTPUT_DIR/analysis/sensing/{bs,ue}_sensing_report.json"
