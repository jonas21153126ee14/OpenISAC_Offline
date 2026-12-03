"""Run one bounded VMware TDD target scene and retain plot-ready evidence.

The script uses the current BS/UE/ChannelSimulator binaries, mock BBox Lite,
recorded sensing/channel grids, classified 16QAM samples, and internal PRBS.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

import numpy as np
import yaml
import zmq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.constellation_stream import decode_message
from scripts.sensing_runtime_protocol import (
    build_control_command, make_control_dealer, make_tcp_endpoint,
)

PROFILE = ROOT / "config" / "1202" / "04_Fixed_16QAM_Power"
SCENES = {
    "single": [{"range_m": 150.0, "velocity_mps": 6.0,
                "gain_db": -15.0, "angle_deg": 0.0}],
    "dual": [{"range_m": 150.0, "velocity_mps": 6.0,
              "gain_db": -15.0, "angle_deg": 0.0},
             {"range_m": 450.0, "velocity_mps": -8.0,
              "gain_db": -17.0, "angle_deg": 0.0}],
}
HIGH_RATE_SCENES = {
    "single": [{"range_m": 3.0, "velocity_mps": 3.0,
                "gain_db": -15.0, "angle_deg": 0.0}],
    "dual": [{"range_m": 3.0, "velocity_mps": 3.0,
              "gain_db": -15.0, "angle_deg": 0.0},
             {"range_m": 8.0, "velocity_mps": -3.0,
              "gain_db": -17.0, "angle_deg": 0.0}],
}


def send_epoch(role: str, epoch: int) -> None:
    sock = make_control_dealer(make_tcp_endpoint(
        "127.0.0.1", 9999 if role == "BS" else 10001))
    try:
        sock.send(build_control_command(b"MRST", epoch))
    finally:
        sock.close(linger=500)


def measurement_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--scene", choices=SCENES, required=True)
    p.add_argument("--build", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--max-seconds", type=float, default=75)
    p.add_argument("--high-rate", action="store_true",
                   help="153.6 MS/s, FFT 1536, 1000 active carriers, VMware-sized TDD frame")
    p.add_argument("--fftw-wisdom", type=Path,
                   help="Optional FFTW wisdom from a prior run to shorten cold startup")
    p.add_argument("--measurement-air-seconds", type=float, default=30.0,
                   help="High-rate PRBS duration in simulated air time")
    p.add_argument("--warmup-air-seconds", type=float, default=3.0,
                   help="High-rate UE receive warmup after its latest timed start")
    p.add_argument("--comm-target-gain-db", type=float, default=-50.0,
                   help="Diagnostic bistatic comm echo gain; sensing target gains remain unchanged")
    p.add_argument("--sensing-first-only", action="store_true",
                   help="Diagnostic: omit the second monostatic target")
    p.add_argument("--comm-first-only", action="store_true",
                   help="Diagnostic: omit the second bistatic communication echo")
    p.add_argument("--disable-secondary-sync", action="store_true",
                   help="Diagnostic: use a unique main ZC symbol for acquisition")
    p.add_argument("--log-sync-info", action="store_true",
                   help="Diagnostic: log synchronization decisions")
    args = p.parse_args()
    if args.high_rate and (args.measurement_air_seconds <= 0 or args.warmup_air_seconds < 0):
        p.error("high-rate air durations must be positive")
    scenes = HIGH_RATE_SCENES if args.high_rate else SCENES
    sensing_targets = scenes[args.scene][:1] if args.sensing_first_only else scenes[args.scene]
    comm_targets = scenes[args.scene][:1] if args.comm_first_only else scenes[args.scene]
    high_rate_frame_seconds = 5536 * (1536 + 128) / 153_600_000
    high_rate_packets = 4 * math.ceil(args.measurement_air_seconds / high_rate_frame_seconds)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    if args.fftw_wisdom:
        shutil.copy2(args.fftw_wisdom, output / "fftw_wisdom.dat")
    session = f"tdd_targets_{args.scene}_{os.getpid()}"
    run_id = f"tdd_{args.scene}_{os.getpid()}"
    configs = {}
    for role in ("BS", "UE"):
        cfg = yaml.safe_load((PROFILE / f"{role}.yaml").read_text(encoding="utf-8"))
        cfg["radio"]["radio_backend"] = "sim"
        if args.high_rate:
            cfg["rf_sampling"].update(sample_rate=153_600_000, bandwidth=100_000_000)
            cfg["ofdm_frame"].update(
                fft_size=1536, cp_length=128, num_symbols=5536,
                sensing_symbol_num=80, dc_null_active_subcarriers=1000,
                pilot_positions=[k + 512 if k >= 512 else k
                                 for k in cfg["ofdm_frame"]["pilot_positions"]],
            )
            if args.disable_secondary_sync:
                cfg["ofdm_frame"]["enable_sec_sync_symbol"] = False
            cfg["uplink"].update(
                symbol_start=1384, symbol_count=2768,
                guard_symbols=1384, dl_guard_symbols=1384,
            )
            cfg["sensing"].update(doppler_fft_size=80, view_doppler_bins=80)
            cfg["sensing"]["range_fft_size"] = 1536
            if role == "BS":
                cfg["sensing"].update(range_fft_size=1536, view_range_bins=1536)
                cfg["sensing"]["paired_frame_queue_size"] = 4
            else:
                cfg["ofdm_frame"]["frame_queue_size"] = 2
                cfg["sync_tracking"]["sync_queue_size"] = 8
                cfg["cpu_cores"]["affinity_mode"] = "manual"
        else:
            cfg["rf_sampling"].update(sample_rate=3_072_000, bandwidth=3_072_000)
            cfg["ofdm_frame"].update(
                num_symbols=160, sensing_symbol_num=10,
                midframe_pilot_symbols=[8, 16, 24, 32],
            )
            cfg["uplink"].update(
                symbol_start=40, symbol_count=80,
                guard_symbols=40, dl_guard_symbols=40,
            )
            cfg["sensing"].update(doppler_fft_size=10, view_doppler_bins=10)
            if role == "BS":
                cfg["sensing"]["symbol_stride"] = 4
        cfg["uplink"]["bs_dl_ul_timing_diff" if role == "BS" else "ue_timing_advance"] = 0
        if role == "BS":
            cfg["sensing"]["rx_channels"][0]["alignment"] = 0
        cfg["power_control"]["coherent_symbols"] = 80 if args.high_rate else 10
        cfg.setdefault("sync_tracking", {})["independent_clock_tracking"] = False
        cfg["simulation"] = dict(
            session=session, enable_comm_rx=True, enable_sensing_rx=True,
            enable_uplink=True, pacing_enabled=True, noise_power_dbfs=-80.0,
            ring_capacity_samples=1 << 22, max_chunk_samples=8192,
            control_port=0, targets=sensing_targets,
            bistatic_targets=[{**target, "gain_db": args.comm_target_gain_db}
                              for target in comm_targets],
            comm_multipath_taps=[dict(delay_samples=0, gain_db=0, phase_deg=0)],
        )
        rec = cfg["offline_recorder"]
        rec.update(enable=True, output_dir=str(output / f"{role}_recording"),
                   dataset_id=f"{run_id}_{role.lower()}",
                   start_trigger="first_payload", max_frames=4 if args.high_rate else 16,
                   frame_stride=1, queue_capacity_frames=4 if args.high_rate else 128,
                   save_raw_iq=False, save_grid=not args.high_rate, save_bits=False,
                   save_channel=True, save_llr=False, save_rd=False)
        if role == "UE":
            rec["capture_pre_sync_raw_iq"] = False
        cfg["measurement"].update(
            measurement_enable=True, measurement_run_id=run_id,
            measurement_output_dir=str(output / f"{role}_measure"),
            measurement_packets_per_point=high_rate_packets if args.high_rate else 100,
            measurement_max_packets_per_frame=4,
        )
        cfg["logging"]["modules"]["channelsim"] = "info"
        if args.log_sync_info:
            cfg["logging"]["modules"]["sync"] = "info"
        configs[role] = cfg
        (output / f"{role}.yaml").write_text(
            yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    env = dict(os.environ, OPENISAC_ASSET_DIR=str(ROOT), OMP_NUM_THREADS="1")
    bridge_events: list[dict] = []
    constellation: list[complex] = []
    overview_samples: list[complex] = []
    processes: dict[str, subprocess.Popen] = {}
    logs = []
    started = time.monotonic()
    bridge_file = (output / "BBoxBridge.log").open("w", encoding="utf-8")

    def read_bridge(pipe) -> None:
        for line in pipe:
            elapsed = time.monotonic() - started
            bridge_file.write(line)
            bridge_file.flush()
            match = re.search(r"BBox Lite mode=(TX|RX)", line)
            if match:
                bridge_events.append(dict(seconds=elapsed, mode=match.group(1)))

    receiver = zmq.Context.instance().socket(zmq.SUB)
    receiver.setsockopt(zmq.SUBSCRIBE, b"")
    receiver.setsockopt(zmq.LINGER, 0)
    receiver.connect(f"tcp://127.0.0.1:{configs['UE']['network_output']['constellation_port']}")
    last_frame = -1
    last_overview_frame = -1
    epoch_started = False
    epoch_finished = False
    complete_at = None
    next_air_check = 0.0
    air_seconds = 0.0
    ue_stream_start = None
    epoch_air_start = None
    epoch_wall_start = None
    run_error = None
    try:
        bridge = subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "scripts" / "bbox_lite_bridge.py"), "--mock"],
            cwd=output, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, env=env)
        processes["BBoxBridge"] = bridge
        thread = threading.Thread(target=read_bridge, args=(bridge.stdout,), daemon=True)
        thread.start()
        time.sleep(0.8)
        order = ("ChannelSimulator", "UE", "BS") if args.high_rate else ("ChannelSimulator", "BS", "UE")
        for name in order:
            handle = (output / f"{name}.log").open("wb")
            logs.append(handle)
            processes[name] = subprocess.Popen(
                [str(args.build.resolve() / name)], cwd=output,
                stdout=handle, stderr=subprocess.STDOUT, env=env)
            time.sleep(0.8)
            if args.high_rate and name == "UE":
                deadline = time.monotonic() + 240
                while time.monotonic() < deadline:
                    if processes[name].poll() is not None:
                        raise RuntimeError("UE exited before timed RX startup")
                    if re.search(r"timed RX/UL-TX stream start at [0-9.]+ s",
                                 (output / "UE.log").read_text(errors="replace")):
                        break
                    time.sleep(0.5)
                else:
                    raise RuntimeError("UE timed RX startup did not complete within 240 s")
        while time.monotonic() - started < args.max_seconds:
            if any(proc.poll() is not None for proc in processes.values()):
                raise RuntimeError("a process exited early; inspect logs")
            elapsed = time.monotonic() - started
            if args.high_rate and elapsed >= next_air_check:
                next_air_check = elapsed + 0.5
                sim_log = (output / "ChannelSimulator.log").read_text(errors="replace")
                air_values = re.findall(r"produced \d+ samples \(([0-9.]+) s of air time\)", sim_log)
                if air_values:
                    air_seconds = float(air_values[-1])
                ue_log = (output / "UE.log").read_text(errors="replace")
                start_matches = re.findall(r"timed RX stream start at ([0-9.]+) s", ue_log)
                if start_matches:
                    ue_stream_start = float(start_matches[-1])
            ready_for_measurement = (
                ue_stream_start is not None and
                air_seconds >= ue_stream_start + args.warmup_air_seconds
                if args.high_rate else elapsed >= 6)
            if not epoch_started and ready_for_measurement:
                send_epoch("UE", 1)
                time.sleep(0.15)
                send_epoch("BS", 1)
                epoch_started = True
                epoch_air_start = air_seconds
                epoch_wall_start = time.monotonic() - started
            for _ in range(20):
                try:
                    parts = receiver.recv_multipart(flags=zmq.NOBLOCK)
                except zmq.Again:
                    break
                meta, overview, groups = decode_message(parts)
                if meta and meta["frame"] > last_overview_frame and len(overview):
                    last_overview_frame = meta["frame"]
                    data = overview[np.asarray(meta["data_indices"], dtype=int)][::4]
                    overview_samples.extend(data[np.isfinite(data)][:250])
                for group, samples in groups:
                    if group["id"] != 2 or group["frame"] <= last_frame:
                        continue
                    last_frame = group["frame"]
                    good = samples[(samples["power"] > 0) &
                                   np.isfinite(samples["i"]) &
                                   np.isfinite(samples["q"])][:3000]
                    constellation.extend((good["i"] + 1j * good["q"]) /
                                         np.sqrt(good["power"]))
            rows = measurement_rows(output / "BS_measure" / "bs_measurement_summary.csv")
            complete = any(int(row["epoch_id"]) == 1 and
                           int(row["packets_sent"]) >= (high_rate_packets if args.high_rate else 100)
                           for row in rows)
            if complete and complete_at is None:
                complete_at = time.monotonic()
            # UE demodulation can trail the BS transmitter by several seconds
            # under VMware. Keep epoch 1 active until the receiver catches up.
            if (args.high_rate and epoch_air_start is not None and complete and
                    air_seconds >= epoch_air_start + args.measurement_air_seconds + 2.0):
                epoch_finished = True
                break
            if (not args.high_rate and complete_at is not None and
                    time.monotonic() - complete_at >= 15):
                epoch_finished = True
                break
            time.sleep(0.02)
    except Exception as exc:
        run_error = repr(exc)
    finally:
        for name in ("UE", "BS", "ChannelSimulator", "BBoxBridge"):
            proc = processes.get(name)
            if proc is not None and proc.poll() is None:
                proc.send_signal(signal.SIGINT)
            if proc is not None:
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        for handle in logs:
            handle.close()
        if bridge.stdout is not None:
            bridge.stdout.close()
        thread.join(timeout=2)
        bridge_file.close()
        receiver.close(0)

    with (output / "switch_events.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["seconds", "mode"])
        writer.writeheader()
        writer.writerows(bridge_events)
    np.save(output / "classified_16qam.npy", np.asarray(constellation, np.complex64))
    np.save(output / "equalized_overview.npy", np.asarray(overview_samples, np.complex64))
    sent = measurement_rows(output / "BS_measure" / "bs_measurement_summary.csv")
    received = measurement_rows(output / "UE_measure" / "ue_measurement_summary.csv")
    sample_rate = 153_600_000 if args.high_rate else 3_072_000
    fft_size = 1536 if args.high_rate else 1024
    active_carriers = 1000 if args.high_rate else 800
    report = dict(scene=args.scene, targets=sensing_targets,
                  requested_scene_targets=scenes[args.scene],
                  comm_targets=comm_targets,
                  vmware=True, backend="sim", mock_bbox=True,
                  sample_rate=sample_rate, rf_bandwidth=100_000_000 if args.high_rate else sample_rate,
                  fft_size=fft_size, active_carriers=active_carriers,
                  occupied_bandwidth_hz=active_carriers*sample_rate/fft_size,
                  frame_symbols=5536 if args.high_rate else 160,
                  constellation="16QAM", measurement="internal_prbs",
                  elapsed_seconds=time.monotonic()-started,
                  simulated_air_seconds=air_seconds if args.high_rate else None,
                  ue_stream_start_seconds=ue_stream_start if args.high_rate else None,
                  epoch_air_start_seconds=epoch_air_start if args.high_rate else None,
                  epoch_wall_start_seconds=epoch_wall_start if args.high_rate else None,
                  measurement_air_seconds=args.measurement_air_seconds if args.high_rate else None,
                  comm_target_gain_db=args.comm_target_gain_db,
                  secondary_sync_enabled=not args.disable_secondary_sync,
                  epoch_started=epoch_started, epoch_finished=epoch_finished,
                  bs_measurement=sent, ue_measurement=received,
                  switch_events=len(bridge_events),
                  classified_samples=len(constellation), error=run_error,
                  equalized_overview_samples=len(overview_samples),
                  exit_codes={name: proc.returncode for name, proc in processes.items()})
    (output / "run.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2), flush=True)
    if run_error or not epoch_started or not epoch_finished or not bridge_events or not constellation:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
