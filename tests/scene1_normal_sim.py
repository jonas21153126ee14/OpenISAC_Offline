"""Exercise the Scene 1 NORMAL frame and measure CSI-to-DL activation on air."""

import argparse
from collections import Counter
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time

import numpy as np
import yaml


ROOT = Path(__file__).resolve().parents[1]
def prepare(output, mode, mock_switch):
    session = f"scene1_{mode}_{os.getpid()}"
    profile = ROOT / "config" / ("scene1_fast_sim" if mode == "fast" else "scene1_normal_sim")
    for role in ("BS", "UE"):
        cfg = yaml.safe_load((profile / f"{role}.yaml").read_text())
        cfg["simulation"]["session"] = session
        if role == "BS":
            cfg["power_control"]["csi_feedback_require_next_frame"] = mode == "strict"
        elif not mock_switch:
            cfg["uplink"]["bbox_lite"]["enabled"] = False
        (output / f"{role}.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))


def read_events(output, role):
    return [json.loads(line)
            for file in (output / "data").rglob("events.jsonl") if role in file.parent.name
            for line in file.read_text().splitlines() if line]


def field(event, name):
    match = re.search(rf"(?:^|[, ]){name}=(\d+)", event.get("detail", ""))
    return int(match[1]) if match else None


def summarize(output, mode, sent, received):
    cfg = yaml.safe_load((output / "BS.yaml").read_text())
    ofdm = cfg["ofdm_frame"]
    uplink = cfg["uplink"]
    symbol_ms = (ofdm["fft_size"] + ofdm["cp_length"]) * 1000 / cfg["rf_sampling"]["sample_rate"]
    logs = {role: (output / f"{role}.log").read_text(errors="replace")
            for role in ("BS", "UE", "ChannelSimulator", "BBoxBridge")}
    bs_events = read_events(output, "scene1_bs")
    ue_events = read_events(output, "scene1_ue")
    feedback = [e for e in bs_events if e["event"] == "communication_csi_feedback_received_bs"]
    feedback_lag = Counter(field(e, "bs_next_air_frame") - e["air_frame_seq"] for e in feedback)
    staged = {field(e, "plan_id"): field(e, "source_air_frame") for e in bs_events
              if e["event"] == "power_control_candidate_generated"}
    active = []
    by_token = {field(e, "token"): e for e in feedback}
    selections = {field(e, "token"): e for e in bs_events
                  if e["event"] == "fast_dl_profile_selected"}
    for event in bs_events:
        if mode == "fast" and event["event"] == "fast_dl_profile_transmitted":
            token = field(event, "token")
            receipt = by_token[token]
            source = receipt["air_frame_seq"]
            cursor = field(receipt, "bs_next_air_frame")
            air = event["air_frame_seq"]
            active.append({"plan": field(event, "plan_id"), "token": token,
                           "source_frame": source, "tx_frame": air,
                           "latency_frames": air - source,
                           "from_csi_receipt_frames": air - cursor,
                           "selection_host_ms": round(
                               (selections[token]["host_time_ns"] - receipt["host_time_ns"]) / 1e6, 3),
                           "from_csi_receipt_host_ms": round(
                               (event["host_time_ns"] - receipt["host_time_ns"]) / 1e6, 3)})
            continue
        if event["event"] != "power_control_plan_tx_active":
            continue
        plan = field(event, "plan_id")
        source = staged.get(plan)
        air = event.get("air_frame_seq")
        if source is not None and air is not None:
            active.append({"plan": plan, "source_frame": source, "tx_frame": air,
                           "latency_frames": air - source})
    range_peaks = []
    range_bin_m = 299_792_458 / (2 * 122_880_000)
    for file in (output / "data").rglob("rd_complex.npy"):
        rd = np.load(file, mmap_mode="r")
        peak = int(np.argmax(np.sum(np.abs(rd) ** 2, axis=0)))
        range_peaks.append({"bin": peak, "range_m": peak * range_bin_m,
                            "file": str(file.relative_to(output))})
    return {
        "mode": mode,
        "frame_ms": ofdm["num_symbols"] * symbol_ms,
        "guard_ms": [uplink.get(key, 0) * symbol_ms for key in ("guard_symbols", "dl_guard_symbols")],
        "ue_entered_normal": "receiver state NORMAL" in logs["UE"],
        "udp_sent": sent,
        "udp_received_unique": {key: len(value) for key, value in received.items()},
        "late_zc_feedback_enqueued_ue": sum(e["event"] == "communication_csi_feedback_enqueued_ue"
                                             and field(e, "late_zc_symbol") == 339 for e in ue_events),
        "feedback_accepted_bs": len(feedback),
        "feedback_arrival_lag_frames": dict(sorted(feedback_lag.items())),
        "feedback_received_after_next_frame": sum(
            (field(e, "bs_next_air_frame") or 0) > (field(e, "target_air_frame") or 0)
            for e in feedback),
        "next_frame_missed_at_receive": logs["BS"].count("csi_next_frame_deadline_missed_at_receive"),
        "next_frame_missed_at_plan_ready": logs["BS"].count("csi_next_frame_deadline_missed_at_plan_ready"),
        "plans_transmitted": active,
        "fast_profile_headers_decoded_ue": dict(Counter(
            field(e, "profile_tag") for e in ue_events
            if e["event"] == "fast_dl_profile_header_decoded_ue")),
        "fast_profile_headers_decoded_before_dl_end": sum(
            e["event"] == "fast_dl_profile_header_decoded_ue" and field(e, "early") == 1
            for e in ue_events),
        "plan_ack_events": sum("plan" in e["event"] and "ack" in e["event"]
                               for e in bs_events + ue_events),
        "legacy_plan_announcement_events": sum("plan_announcement" in e["event"]
                                               for e in bs_events + ue_events),
        "bbox_mock_tx_commands": logs["BBoxBridge"].count("mode=TX"),
        "bbox_mock_rx_commands": logs["BBoxBridge"].count("mode=RX"),
        "sensing_target_range_m": 8.0,
        "sensing_range_peaks": range_peaks,
    }


def run(build, output, duration):
    processes = []
    sent = {"DL": 0, "UL": 0}
    received = {"DL": set(), "UL": set()}
    with ExitStack() as stack:
        env = dict(os.environ, OPENISAC_ASSET_DIR=str(ROOT), OMP_NUM_THREADS="1")

        def start(name, command):
            log = stack.enter_context((output / f"{name}.log").open("wb"))
            process = subprocess.Popen(command, cwd=output, env=env,
                                       stdout=log, stderr=subprocess.STDOUT)
            processes.append((name, process))

        sender = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        listeners = {}
        for link, port in (("DL", 50001), ("UL", 50003)):
            listener = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            listener.bind(("127.0.0.1", port))
            listener.setblocking(False)
            listeners[link] = listener
        try:
            start("BBoxBridge", [sys.executable, "-u", str(ROOT / "scripts/bbox_lite_bridge.py"), "--mock"])
            time.sleep(0.4)
            start("ChannelSimulator", [str(build / "ChannelSimulator")])
            time.sleep(0.5)
            start("UE", [str(build / "UE")])
            time.sleep(1.0)
            start("BS", [str(build / "BS")])
            hard_limit = time.monotonic() + duration + 150
            finish = None
            next_send = 0.0
            while time.monotonic() < hard_limit:
                for name, process in processes:
                    if process.poll() is not None:
                        raise RuntimeError(f"{name} exited with status {process.returncode}")
                if finish is None:
                    if "receiver state NORMAL" not in (output / "UE.log").read_text(errors="replace"):
                        time.sleep(0.3)
                        continue
                    finish = time.monotonic() + duration
                now = time.monotonic()
                if now >= finish + 3.0:
                    break
                if now < finish and now >= next_send:
                    for link, port in (("DL", 50000), ("UL", 50002)):
                        payload = f"SCENE1_{link}_{sent[link]:06d}".encode()
                        sender.sendto(payload, ("127.0.0.1", port))
                        sent[link] += 1
                    next_send = now + 0.20
                for link, listener in listeners.items():
                    while True:
                        try:
                            data = listener.recv(65536)
                        except BlockingIOError:
                            break
                        if re.fullmatch(f"SCENE1_{link}_".encode() + rb"\d{6}", data):
                            received[link].add(data)
                time.sleep(0.02)
        finally:
            for _, process in reversed(processes):
                if process.poll() is None:
                    process.send_signal(signal.SIGINT)
            for _, process in processes:
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
    return sent, received


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--mode", choices=("strict", "delayed", "fast"), required=True)
    parser.add_argument("--seconds", type=float, default=25.0)
    parser.add_argument("--no-mock-switch", action="store_true",
                        help="bypass the mock bridge to isolate the PHY timing")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    prepare(output, args.mode, not args.no_mock_switch)
    sent, received = run(args.build.resolve(), output, args.seconds)
    summary = summarize(output, args.mode, sent, received)
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    plans = summary["plans_transmitted"]
    plan_timing_ok = (all(plan["latency_frames"] == 1 for plan in plans)
                      if args.mode == "strict" else bool(plans))
    if args.mode == "fast":
        plan_timing_ok = (plan_timing_ok and summary["plan_ack_events"] == 0
                          and summary["legacy_plan_announcement_events"] == 0
                          and bool(summary["fast_profile_headers_decoded_ue"])
                          and summary["fast_profile_headers_decoded_before_dl_end"] > 0
                          and summary["udp_received_unique"] == summary["udp_sent"]
                          and all(abs(guard_ms - 5) < 0.001 for guard_ms in summary["guard_ms"])
                          and (args.no_mock_switch or
                               (summary["bbox_mock_tx_commands"] > 0 and
                                summary["bbox_mock_rx_commands"] > 0)))
    target_seen = any(abs(peak["range_m"] - summary["sensing_target_range_m"]) < 1.3
                      for peak in summary["sensing_range_peaks"])
    return 0 if (summary["ue_entered_normal"] and summary["feedback_accepted_bs"]
                 and summary["late_zc_feedback_enqueued_ue"]
                 and all(summary["udp_received_unique"].values())
                 and plan_timing_ok and target_seen) else 1


if __name__ == "__main__":
    sys.exit(main())
