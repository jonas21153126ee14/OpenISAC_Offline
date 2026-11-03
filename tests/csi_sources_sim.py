"""Bounded software-radio integration test, isolated new directory, no RF hardware.

python3 tests/csi_sources_sim.py --build BUILD --output NEW_DIR --seconds 35
"""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import socket
import statistics
import subprocess
import time

import yaml
from constellation_sim_smoke import make_configs

ROOT = Path(__file__).resolve().parents[1]
MODES = ("sensing_only", "uplink_reciprocity", "downlink_feedback")


def configurations(mode, output):
    bs, ue = make_configs(announce_only=True)
    for role, cfg in (("bs", bs), ("ue", ue)):
        enabled = mode != "sensing_only"
        cfg["ofdm_frame"].update(enable_sec_sync_symbol=False, enable_cfo_training_sequence=False)
        cfg.setdefault("sync_tracking", {}).update(independent_clock_tracking=False, predictive_delay=False)
        cfg["uplink"].update(enabled=enabled, symbol_start=90, symbol_count=10,
            guard_symbols=1, bs_dl_ul_timing_diff=0, ue_timing_advance=0,
            idle_waveform="random_qpsk")
        cfg["simulation"].update(enable_uplink=enabled, snr_control_enable=False,
            noise_power_dbfs=-70, cfo_hz=0, ring_capacity_samples=1048576,
            comm_multipath_taps=[dict(delay_samples=0, gain_db=0, phase_deg=0)])
        cfg["power_control"].update(optimizer_enabled=role == "bs",
            optimizer_monostatic_only=not enabled, optimizer_standalone_monostatic=False,
            dynamic_announcement_only=not enabled, optimizer_sensing_mode="MF",
            optimizer_communication_csi_source=mode if enabled else "downlink_feedback",
            optimizer_minimum_average_rate=2, optimizer_average_power=1, optimizer_peak_power=4,
            optimizer_communication_noise=.0094, optimizer_sensing_noise=.0094,
            optimizer_dual_search_rate_samples=31, optimizer_dual_search_power_samples=41,
            optimizer_bilevel_max_iterations=100, optimizer_max_solve_ms=200,
            csi_min_observations=2, optimizer_update_interval_frames=8,
            csi_feedback_interval_frames=8, communication_csi_max_age_frames=128,
            communication_csi_max_age_ms=6000, csi_feedback_group_size=16,
            optimizer_joint_csi_max_age_frames=128, optimizer_activation_lead_frames=4,
            dynamic_announcement_interval_frames=2, dynamic_announcement_guard_frames=4,
            dynamic_minimum_announcements=2, experiment_tx_rms=0)
        cfg["offline_recorder"] = dict(enable=True, output_dir=str(output / "recordings"),
            dataset_id=role, node_id=role + "0", profile="isac_full", start_trigger="immediate",
            frame_stride=8, max_frames=24, queue_capacity_frames=128,
            save_raw_iq=False, save_grid=True, save_channel=True, save_bits=False,
            save_llr=False, save_rd=False, yaml_snapshots=["BS.yaml", "UE.yaml"])
        cfg["logging"]["modules"].update(sensing="info", demod="info", config="info", ul_rx="info", ul_tx="info")
    return bs, ue


def event_records(output):
    records = []
    for path in output.glob("recordings/**/events.jsonl"):
        for line in path.read_text().splitlines():
            item = json.loads(line)
            item["node"] = path.parent.name
            records.append(item)
    return records


def fields(event):
    return dict(re.findall(r"([\w]+)=([^, ]+)", event.get("detail", "")))


def stats(values):
    if not values:
        return dict(count=0)
    x = sorted(values)
    return dict(count=len(x), median_ms=statistics.median(x), p95_ms=x[min(len(x)-1, int(.95*len(x)))], max_ms=max(x))


def run(mode, args):
    output = (args.output / mode).resolve()
    output.mkdir(parents=True, exist_ok=False)
    bs, ue = configurations(mode, output)
    if args.production_timing:
        for cfg in (bs, ue):
            cfg["rf_sampling"].update(sample_rate=30_720_000, bandwidth=30_720_000)
            # Empty bistatic_targets means "reuse monostatic targets" in the hub.
            # An explicit zero-amplitude path isolates the unit-tap comm channel;
            # otherwise the 1500 m target exceeds CP at this sample rate.
            cfg["simulation"]["bistatic_targets"] = [dict(range_m=0, velocity_mps=0, gain_db=-1000, angle_deg=0)]
            cfg["power_control"].update(csi_min_observations=8, optimizer_update_interval_frames=128,
                csi_feedback_interval_frames=128, communication_csi_max_age_frames=512,
                communication_csi_max_age_ms=2000, optimizer_activation_lead_frames=64)
            cfg["offline_recorder"].update(start_frame=1024, frame_stride=128, max_frames=24)
    if args.fault == "expired":
        bs["power_control"]["communication_csi_max_age_ms"] = 1
    elif args.fault == "source_mismatch":
        ue["power_control"]["optimizer_communication_csi_source"] = "uplink_reciprocity"
    if args.fault:
        for cfg in (bs, ue):
            cfg["offline_recorder"]["max_frames"] = 4
    for name, cfg in (("BS", bs), ("UE", ue)):
        (output / (name + ".yaml")).write_text(yaml.safe_dump(cfg, sort_keys=False))
    env = dict(os.environ, OPENISAC_ASSET_DIR=str(ROOT), OMP_NUM_THREADS="1")
    processes, logs = [], []
    sender, receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", ue["network_output"]["udp_output_port"]))
    receiver.setblocking(False)
    payload = b"CSI_SOURCE_VERIFIED_" + bytes(range(256)) * 4
    decoded = sent = 0
    error = None
    try:
        for name in ("ChannelSimulator", "UE", "BS"):
            log = (output / (name + ".log")).open("wb")
            logs.append(log)
            processes.append(subprocess.Popen([str(args.build.resolve() / name)],
                cwd=output, env=env, stdout=log, stderr=subprocess.STDOUT))
            time.sleep(.8)
        started, next_send = time.monotonic(), time.monotonic()
        while time.monotonic() - started < args.seconds:
            if any(p.poll() is not None for p in processes):
                raise RuntimeError("process exited early")
            if time.monotonic() >= next_send:
                sender.sendto(payload, ("127.0.0.1", bs["network_output"]["udp_input_port"]))
                sent += 1
                next_send = time.monotonic() + .08
            try:
                while True:
                    decoded += receiver.recv(65536) == payload
            except BlockingIOError:
                pass
            time.sleep(.005)
    except Exception as exc:
        error = str(exc)
    finally:
        for p in reversed(processes):
            if p.poll() is None:
                p.send_signal(signal.SIGINT)
        for p in processes:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        for log in logs:
            log.close()
        sender.close()
        receiver.close()
    events = event_records(output)
    counts = {}
    for e in events:
        counts[e["event"]] = counts.get(e["event"], 0) + 1
    candidates = [e for e in events if "solve_ms" in fields(e)]
    received = {fields(e).get("token"): e for e in events if e["event"] == "communication_csi_feedback_received_bs"}
    uplink_received = {fields(e).get("csi_sequence"): e for e in events if e["event"] == "communication_csi_received_bs"}
    active = {fields(e).get("plan_id"): e for e in events if e["event"] == "power_control_plan_tx_active"}
    ue_active = {fields(e).get("plan_id") for e in events if e["event"] == "power_control_plan_activated_ue"}
    latencies, csi_latencies = [], []
    for e in candidates:
        f = fields(e)
        r, a = received.get(f.get("token")), active.get(f.get("plan_id"))
        if r and a:
            latencies.append((a["host_time_ns"] - r["host_time_ns"]) / 1e6)
        origin = r or uplink_received.get(f.get("csi_sequence"))
        if origin and a:
            csi_latencies.append((a["host_time_ns"] - origin["host_time_ns"]) / 1e6)
    metadata = []
    for path in output.glob("recordings/**/metadata.json"):
        item = json.loads(path.read_text())
        if item.get("power_control_candidate"):
            metadata.append(item["power_control_candidate"])
    health = {str(p.relative_to(output)): json.loads(p.read_text())
        for p in output.glob("recordings/**/recorder_stats.json")}
    health_ok = bool(health) and all(s[k] == 0 for s in health.values() for k in
        ("frames_not_submitted", "frames_dropped_queue_full", "writer_failures", "events_dropped_queue_full"))
    result = dict(mode=mode, fault=args.fault, sample_rate_hz=bs["rf_sampling"]["sample_rate"],
        production_timing=args.production_timing, evidence="software_simulation_not_hardware", decoded_exact_payloads=decoded,
        sent_payloads=sent, error=error, exit_codes=[p.returncode for p in processes], event_counts=counts,
        solve=stats([float(fields(e)["solve_ms"]) for e in candidates]),
        feedback_receipt_to_tx_activation=stats(latencies),
        csi_available_to_tx_activation=stats(csi_latencies),
        active_plan_ids=sorted(active), source_values=sorted({fields(e).get("communication_csi_source", "") for e in candidates}),
        ue_active_plan_ids=sorted(ue_active), recorder_health=health, recorder_health_ok=health_ok,
        model_ber_enforced=sorted({m.get("communication_ber_enforced") for m in metadata}),
        held_reasons=sorted({e.get("detail", "") for e in events if e["event"] == "communication_csi_held"})[:20])
    isolated = (counts.get("communication_csi_feedback_received_bs", 0) == 0
        if mode != "downlink_feedback" else counts.get("communication_csi_received_bs", 0) == 0)
    result["pass"] = (error is None and decoded > 0 and all(p.returncode == 0 for p in processes)
        and health_ok and isolated and len(set(active) & ue_active) >= 2
        and result["model_ber_enforced"] == [mode != "sensing_only"]
        and result["source_values"] == (["none"] if mode == "sensing_only" else [mode])
        and (mode != "downlink_feedback" or len(latencies) >= 2))
    if args.fault:
        expected_reason = "csi_expired" if args.fault == "expired" else "selected_communication_csi_missing"
        result["pass"] = (error is None and decoded > 0 and health_ok and not active and not ue_active
            and not candidates and isolated and all(p.returncode == 0 for p in processes)
            and any(expected_reason in e.get("detail", "") for e in events if e["event"] == "communication_csi_held")
            and (args.fault != "expired" or counts.get("communication_csi_feedback_enqueued_ue", 0) > 0))
    (output / "result.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=35)
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--fault", choices=("expired", "source_mismatch"))
    parser.add_argument("--production-timing", action="store_true", help="30.72 MS/s and production CSI age/update defaults")
    args = parser.parse_args()
    if args.fault and args.mode != "downlink_feedback":
        parser.error("--fault requires --mode downlink_feedback")
    args.output.mkdir(parents=True, exist_ok=False)
    results = [run(mode, args) for mode in ([args.mode] if args.mode else MODES)]
    (args.output / "results.json").write_text(json.dumps(results, indent=2))
    return 0 if all(r["pass"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
