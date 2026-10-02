"""Bounded Linux software-only smoke test; writes only into a NEW output folder.

python tests/constellation_sim_smoke.py --build /path/to/build --output /tmp/new-run
Add --legacy to test ordinary QPSK. Never selects a physical radio backend.
"""
import argparse
import copy
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import uuid

import yaml
import zmq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.constellation_stream import ConstellationState
from scripts.experiment_config import hardware_config


def make_configs(*, legacy=False, announce_only=False):
    """Isolated software-radio configuration shared by the bounded test runners."""
    bs = yaml.safe_load((ROOT / "config/BS_Sim_Record.yaml").read_text(encoding="utf-8"))
    ue = yaml.safe_load((ROOT / "config/UE_Sim_Record.yaml").read_text(encoding="utf-8"))
    names = ["QPSK", "16QAM", "64QAM", "256QAM", "8APSK", "16APSK", "32APSK",
             "A-64APSK", "B-64APSK", "C-64APSK", "D-16APSK", "E-16APSK", "F-16APSK",
             "B-64APSK-offset", "C-64APSK-offset", "D-16APSK-offset"]
    fixed = dict(enabled=True, optimizer_enabled=False, dynamic_enabled=False, plan_id=2100,
                 activation_frame=0, default_constellation="QPSK", default_power_linear=1.,
                 minimum_average_rate=0., ber_threshold=1.e-4, coherent_symbols=16,
                 allocations=[dict(first_subcarrier=i*64, last_subcarrier=(i+1)*64-1,
                                   constellation=name, power_linear=1.) for i,name in enumerate(names)])
    # Exercise unequal powers as well as all 16 labels.
    for i, allocation in enumerate(fixed["allocations"]):
        allocation["power_linear"] = 1.0 + (i % 4) * 0.25
    session = "constellation_smoke_" + uuid.uuid4().hex[:12]
    for cfg in (bs, ue):
        cfg["radio"] = {"radio_backend": "sim"}
        cfg["simulation"].update(session=session, pacing_enabled=True, enable_comm_rx=True,
            enable_sensing_rx=False, enable_uplink=False, cfo_hz=0, sample_rate_offset_ppm=0,
            timing_offset_samples=0, snr_control_enable=False, noise_power_dbfs=-100,
            comm_multipath_taps=[dict(delay_samples=0, gain_db=0, phase_deg=0)],
            targets=[], bistatic_targets=[], control_port=21002)
        cfg["rf_sampling"].update(sample_rate=2_000_000, bandwidth=2_000_000)
        cfg["uplink"]["enabled"] = False
        cfg["ofdm_frame"].update(enable_sec_sync_symbol=True, enable_cfo_training_sequence=True)
        cfg["sensing"].update(backend_processing_enabled=False, bi_enabled=False, rx_channel_count=0, rx_channels=[])
        cfg["offline_recorder"] = {"enable": False}
        cfg["power_control"] = dict(enabled=False) if legacy else copy.deepcopy(fixed)
        for key, value in cfg["cpu_cores"].items():
            if key in ("affinity_mode", "reserved_physical_cores"):
                continue
            cfg["cpu_cores"][key] = [-1] * len(value) if isinstance(value, list) else -1
        cfg["logging"] = dict(default_level="warn", timestamps=True, force_error=True,
            modules={"sync": "info", "channelsim": "info"})
        for key, value in cfg["network_output"].items():
            if key.endswith("_port"):
                cfg["network_output"][key] = value + 10000
        cfg.setdefault("runtime", {})["vofa_debug_port"] = 22347 if cfg is ue else 22345
    if announce_only:
        sensing = yaml.safe_load((ROOT / "config/BS_Sim_Record.yaml").read_text(encoding="utf-8"))["sensing"]
        sensing.update(rx_channel_count=1, rx_channels=sensing["rx_channels"][:1],
                       backend_processing_enabled=False, symbol_stride=20)
        bs["sensing"] = sensing
        for role, cfg in (("BS", bs), ("UE", ue)):
            cfg["simulation"].update(enable_sensing_rx=True,
                targets=[dict(range_m=300, velocity_mps=0, gain_db=-6, angle_deg=0),
                         dict(range_m=1500, velocity_mps=0, gain_db=-12, angle_deg=0)])
            cfg["power_control"] = hardware_config(role, "announcement")["power_control"]
            cfg["logging"]["modules"].update(sensing="info", demod="info")
        bs["power_control"].update(csi_min_observations=2, optimizer_update_interval_frames=2,
            optimizer_minimum_average_rate=4, dynamic_announcement_guard_frames=20,
            optimizer_activation_lead_frames=4, optimizer_dual_search_rate_samples=11,
            optimizer_dual_search_power_samples=11, dynamic_announcement_interval_frames=2)
    ue["network_output"]["udp_output_ip"] = "127.0.0.1"
    return bs, ue


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=20)
    parser.add_argument("--legacy", action="store_true")
    parser.add_argument("--announce-only", action="store_true", help="BS monostatic optimization and downlink announcements; no CSI/ACK feedback")
    parser.add_argument("--pause-payload-at", type=float, default=-1, help="Seconds after startup to pause only user payload")
    parser.add_argument("--pause-payload-seconds", type=float, default=0)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    bs, ue = make_configs(legacy=args.legacy, announce_only=args.announce_only)
    for name, cfg in (("BS", bs), ("UE", ue)):
        (args.output / f"{name}.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    env = dict(os.environ, OPENISAC_ASSET_DIR=str(ROOT), OMP_NUM_THREADS="1")
    processes, logs = [], []
    context = zmq.Context()
    sub = context.socket(zmq.SUB)
    sub.setsockopt(zmq.SUBSCRIBE, b"")
    sub.setsockopt(zmq.LINGER, 0)
    sub.connect(f"tcp://127.0.0.1:{ue['network_output']['constellation_port']}")
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", ue["network_output"]["udp_output_port"]))
    receiver.setblocking(False)
    state, messages, decoded, errors = ConstellationState(), 0, 0, []
    last_parts = None
    plans = set()
    payload = b"CONSTELLATION_TEST" + bytes(range(256)) * 4
    try:
        for name in ("ChannelSimulator", "UE", "BS"):
            log = (args.output / f"{name}.log").open("wb")
            logs.append(log)
            processes.append(subprocess.Popen([str(args.build.resolve() / name)],
                cwd=args.output, stdout=log, stderr=subprocess.STDOUT, env=env))
            time.sleep(0.8)
        started, next_send = time.monotonic(), time.monotonic()
        while time.monotonic() - started < args.seconds:
            if any(p.poll() is not None for p in processes):
                raise RuntimeError("runtime process exited early; inspect logs")
            if time.monotonic() >= next_send:
                elapsed = time.monotonic() - started
                paused = (args.pause_payload_at >= 0 and args.pause_payload_at <= elapsed <
                          args.pause_payload_at + args.pause_payload_seconds)
                if not paused:
                    sender.sendto(payload, ("127.0.0.1", bs["network_output"]["udp_input_port"]))
                next_send = time.monotonic() + 0.03
            if sub.poll(10):
                parts = sub.recv_multipart()
                try:
                    state.ingest(parts)
                    messages += 1
                    last_parts = parts
                    for history in state.histories.values():
                        if history.plan_id:
                            plans.add(history.plan_id)
                except Exception as exc:
                    errors.append(str(exc))
            try:
                while True:
                    packet = receiver.recv(65536)
                    if packet == payload:
                        decoded += 1
            except BlockingIOError:
                pass
    finally:
        for p in reversed(processes):
            if p.poll() is None:
                p.send_signal(signal.SIGINT)
        for p in processes:
            try:
                p.wait(timeout=8)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        for log in logs:
            log.close()
        sub.close()
        context.term()
        sender.close()
        receiver.close()
    expected = {1} if args.legacy else set(range(1, 17))
    report = dict(mode="legacy" if args.legacy else "fixed16", messages=messages,
        payload_pause=dict(at_seconds=args.pause_payload_at, duration_seconds=args.pause_payload_seconds),
        decoded_payloads=decoded, types=sorted(state.histories), errors=errors,
        exit_codes=[p.returncode for p in processes],
        pass_=set(state.histories) == expected and decoded > 0 and not errors and all(p.returncode == 0 for p in processes))
    if args.announce_only:
        bs_log = (args.output / "BS.log").read_text(errors="replace")
        ue_log = (args.output / "UE.log").read_text(errors="replace")
        acknowledged = bs_log.count("UE ACK accepted")
        report.update(mode="monostatic_announcement_only", plans=sorted(plans),
            acknowledged=acknowledged, rf_uplink_enabled=bs["uplink"]["enabled"] or ue["uplink"]["enabled"])
        report["pass_"] = (messages > 0 and decoded > 0 and not errors and
            all(p.returncode == 0 for p in processes) and not report["rf_uplink_enabled"] and
            (len(plans) >= 2 and acknowledged == 0 and "queued ACK" not in ue_log))
    if last_parts:
        for index, part in enumerate(last_parts):
            (args.output / f"last_part{index}.bin").write_bytes(part)
    (args.output / "result.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report), flush=True)
    return 0 if report["pass_"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
