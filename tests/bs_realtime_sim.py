"""Bounded BS timing + exact DL payload test; software radio only.

The channel simulator is backpressured: low frame throughput cannot certify an
RF deadline. Report BS timings and simulator throughput separately.
"""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import socket
import struct
import subprocess
import time
import yaml
from constellation_sim_smoke import make_configs

ROOT = Path(__file__).resolve().parents[1]

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--build", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--bs-binary", type=Path)
    p.add_argument("--mode", choices=("auto", "manual"), default="auto")
    p.add_argument("--group", choices=("Q", "D-fixed", "D-dynamic"), default="D-dynamic")
    p.add_argument("--sample-rate", type=int, default=61440000)
    p.add_argument("--seconds", type=float, default=20)
    p.add_argument("--bs-cpus", default="")
    p.add_argument("--record-events", action="store_true", help="Record metadata/events to prove both endpoint activations")
    p.add_argument("--record-sensing", action="store_true", help="Keep bounded RD CPI records as well as activation events")
    p.add_argument("--fixed-constellation", default="A-64APSK")
    p.add_argument("--cfo-hz", type=float, default=0)
    p.add_argument("--capture-constellation", action="store_true")
    p.add_argument("--optimized-io", action="store_true",
                   help="Exercise deferred UE control decode and identical MTI file links")
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    allowed = sorted(os.sched_getaffinity(0))
    bs_cpus = list(map(int, args.bs_cpus.split(','))) if args.bs_cpus else allowed[:5]
    other_cpus = sorted(set(allowed) - set(bs_cpus)) or allowed
    bs, ue = make_configs(legacy=args.group == "Q", announce_only=args.group == "D-dynamic")
    # Use the existing, known-good monostatic channel layout in every group.
    sensing = yaml.safe_load((ROOT / "config/BS_Sim_Record.yaml").read_text())["sensing"]
    sensing.update(rx_channel_count=1, rx_channels=sensing["rx_channels"][:1],
                   backend_processing_enabled=True, symbol_stride=20,
                   range_fft_size=1024, doppler_fft_size=100,
                   # The recorder requires the full FFT dimensions. Cropped
                   # viewer output cannot be saved as a full runtime RD array.
                   view_range_bins=1024 if args.record_sensing else 32,
                   view_doppler_bins=100, mti_enabled=False)
    bs["sensing"] = sensing
    for cfg in (bs, ue):
        cfg["rf_sampling"].update(sample_rate=args.sample_rate, bandwidth=args.sample_rate)
        cfg["ofdm_frame"].update(num_symbols=100, sensing_symbol_num=100)
        cfg["simulation"].update(enable_sensing_rx=True, enable_comm_rx=True,
            enable_uplink=False, pacing_enabled=True,
            cfo_hz=args.cfo_hz,
            targets=[dict(range_m=40, velocity_mps=0, gain_db=-6, angle_deg=0)])
        cfg["power_control"]["experiment_tx_rms"] = .05
        cfg["logging"]["modules"].update(mod_profiling="info", sensing="info", config="info", demod="info")
    if args.cfo_hz: ue["sync_tracking"]["independent_clock_tracking"] = True
    bs["cpu_cores"].update(affinity_mode=args.mode, reserved_physical_cores=2,
                            downlink_cpu_cores=[-1, -1, -1, -1], main_cpu_core=-1)
    ue["cpu_cores"].update(affinity_mode="manual", downlink_cpu_cores=[-1,-1,-1],
                            demod_worker_cpu_cores=[], ldpc_worker_cpu_cores=[], main_cpu_core=-1)
    if args.group == "D-fixed":
        for cfg in (bs, ue):
            cfg["power_control"].update(coherent_symbols=100)
            for alloc in cfg["power_control"]["allocations"]:
                alloc["constellation"] = args.fixed_constellation
    if args.group == "D-dynamic":
        bs["power_control"].update(optimizer_sensing_mode="RF", optimizer_minimum_average_rate=6,
            optimizer_coherent_symbols=100, csi_min_observations=32,
            optimizer_update_interval_frames=1024, optimizer_dual_search_rate_samples=31,
            optimizer_dual_search_power_samples=41)
    for name, cfg in (("BS", bs), ("UE", ue)):
        if args.record_events or args.record_sensing:
            cfg["offline_recorder"] = dict(enable=True, output_dir="./recordings",
                dataset_id="deadline_"+name.lower(), node_id=name.lower()+"0", profile="metadata_only",
                start_trigger="immediate", max_frames=0, queue_capacity_frames=64)
            if args.record_sensing and name == "BS":
                # RD is attached to a pre-MTI channel capture; disabling channel
                # capture would also suppress every complete-CPI record.
                cfg["offline_recorder"].update(profile="sensing_full", start_frame=2500,
                    max_frames=16, frame_stride=1,
                    save_raw_iq=False, save_grid=False, save_bits=False, save_channel=True,
                    save_llr=False, save_rd=True)
        if args.optimized_io:
            if name == "UE":
                cfg.setdefault("downlink", {})["defer_control_decode"] = True
            elif args.record_sensing:
                cfg["offline_recorder"]["link_identical_mti"] = True
        (args.output / (name + ".yaml")).write_text(yaml.safe_dump(cfg, sort_keys=False))
    env = dict(os.environ, OPENISAC_ASSET_DIR=str(ROOT), OMP_NUM_THREADS="1")
    env.pop("OPENISAC_CPU_AFFINITY", None)
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", ue["network_output"]["udp_output_port"]))
    receiver.setblocking(False)
    processes, logs, errors, expected, received = {}, [], [], set(), set()
    corrupt = duplicates = 0
    constellation = None
    dc_samples = []
    constellation_frames = {}
    if args.capture_constellation:
        import zmq
        import numpy as np
        from scripts.constellation_stream import decode_message
        constellation = zmq.Context.instance().socket(zmq.SUB)
        constellation.setsockopt(zmq.SUBSCRIBE, b"")
        constellation.setsockopt(zmq.LINGER, 0)
        constellation.connect(f"tcp://127.0.0.1:{ue['network_output']['constellation_port']}")
    try:
        for name in ("ChannelSimulator", "UE", "BS"):
            log = (args.output / (name + ".log")).open("wb")
            logs.append(log)
            binary = args.bs_binary if name == "BS" and args.bs_binary else args.build.resolve() / name
            mask = bs_cpus if name == "BS" else other_cpus
            processes[name] = subprocess.Popen(["taskset", "-c", ','.join(map(str, mask)), str(binary)],
                cwd=args.output, env=env, stdout=log, stderr=subprocess.STDOUT)
            time.sleep(.8)
        start, next_send, seq = time.monotonic(), time.monotonic()+5, 0
        while time.monotonic()-start < args.seconds:
            if any(proc.poll() is not None for proc in processes.values()):
                raise RuntimeError("process exited early")
            if time.monotonic() >= next_send and time.monotonic()-start < args.seconds-3:
                packet = struct.pack("!Q", seq) + bytes(range(256))*4
                expected.add(packet)
                sender.sendto(packet, ("127.0.0.1", bs["network_output"]["udp_input_port"]))
                seq += 1
                next_send = time.monotonic()+.08
            try:
                while True:
                    packet = receiver.recv(65536)
                    if packet not in expected: corrupt += 1
                    elif packet in received: duplicates += 1
                    else: received.add(packet)
            except BlockingIOError:
                pass
            if constellation is not None:
                for _ in range(8):
                    try:
                        parts = constellation.recv_multipart(flags=zmq.NOBLOCK)
                    except zmq.Again:
                        break
                    decoded = decode_message(parts)
                    # Classified payload samples, not idle overview or ideal points.
                    for group, samples in decoded[2]:
                        if group['frame'] <= constellation_frames.get(group['id'], -1):
                            continue
                        constellation_frames[group['id']] = group['frame']
                        selected = samples[samples['subcarrier'] == 0]
                        dc_samples.extend(((selected['i']+1j*selected['q'])/np.sqrt(selected['power'])).tolist())
            time.sleep(.003)
    except Exception as e:
        errors.append(str(e))
    finally:
        # Keep operating evidence separate from shutdown behavior.
        for name in processes:
            (args.output/(name+"_active.log")).write_bytes((args.output/(name+".log")).read_bytes())
        for proc in reversed(list(processes.values())):
            if proc.poll() is None: proc.send_signal(signal.SIGINT)
        for proc in processes.values():
            try: proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                proc.kill(); proc.wait(); errors.append("shutdown timeout")
        for log in logs: log.close()
        sender.close(); receiver.close()
        if constellation is not None: constellation.close(0)
    texts = {n: (args.output/(n+"_active.log")).read_text(errors="replace") for n in processes}
    timings = [float(x) for x in re.findall(r"Average processing time: ([\d.]+) ms", texts.get("BS", ""))]
    stage = [float(x) for x in re.findall(r"Symbol Generation:\s+([\d.]+) us", texts.get("BS", ""))]
    events = {n:{key:t.count(key) for key in ("TX blank frame injected", "seq mismatch", "queue full", "UNDERFLOW", "RESET", "missing packet timing metadata", "TX active plan_id", "staged plan_id")}
              for n,t in texts.items()}
    result = dict(group=args.group, mode=args.mode, sample_rate=args.sample_rate,
        deadline_ms=115200/args.sample_rate*1000, bs_cpus=bs_cpus, other_cpus=other_cpus,
        processing_ms=timings, symbol_generation_us=stage, events=events,
        latency_samples=[int(x) for x in re.findall(r"Latency sample count:\s+(\d+)", texts.get("BS", ""))],
        deadline_reports=[list(map(int,x)) for x in re.findall(r"Deadline misses: (\d+)/(\d+)", texts.get("BS", ""))],
        sent=len(expected), correct=len(received), corrupt=corrupt, duplicates=duplicates,
        errors=errors, exit_codes={n:p.returncode for n,p in processes.items()},
        limitation="Backpressured software radio; timings do not certify physical N310 throughput")
    if dc_samples:
        values = np.asarray(dc_samples, dtype=np.complex64)
        np.save(args.output/"bin0_normalized_iq.npy", values)
        result["bin0"] = dict(samples=len(values), mean_real=float(values.real.mean()),
            mean_imag=float(values.imag.mean()), rms=float(np.sqrt(np.mean(abs(values)**2))))
    result["payload_pass"] = len(expected) >= 20 and received == expected and corrupt == duplicates == 0
    result["timing_pass"] = bool(result["deadline_reports"]) and all(m == 0 for m, _ in result["deadline_reports"])
    result["activation_observed"] = args.group != "D-dynamic" or events.get("BS", {}).get("TX active plan_id", 0) > 0
    result["runtime_clean"] = not errors and all(proc.returncode == 0 for proc in processes.values()) and all(
        counts[key] == 0 for counts in events.values() for key in (
            "TX blank frame injected", "seq mismatch", "queue full", "UNDERFLOW", "RESET", "missing packet timing metadata"))
    # Startup mismatches are retained as failures in the whole-run verdict,
    # not silently dropped when computing a reassuring payload/timing result.
    result["status"] = "PASS" if all(result[k] for k in (
        "payload_pass", "timing_pass", "activation_observed", "runtime_clean")) else "PARTIAL"
    result["recorded_events"] = {}
    for path in args.output.glob("recordings/**/events.jsonl"):
        for line in path.read_text().splitlines():
            event = json.loads(line).get("event", "")
            result["recorded_events"][event] = result["recorded_events"].get(event, 0) + 1
    if (args.record_events or args.record_sensing) and args.group == "D-dynamic":
        result["endpoint_activation_pass"] = all(result["recorded_events"].get(k, 0) > 0 for k in (
            "power_control_plan_activated_bs", "power_control_plan_activated_ue"))
        if not result["endpoint_activation_pass"]: result["status"] = "PARTIAL"
        result["cpi_plan_boundary_pass"] = result["recorded_events"].get("sensing_power_control_plan_boundary", 0) <= (
            result["recorded_events"].get("power_control_plan_activated_bs", 0) + 1)
        if not result["cpi_plan_boundary_pass"]: result["status"] = "PARTIAL"
    if args.record_sensing:
        result["rd_validation"] = validate_rd_records(args.output, args.group)
        if not result["rd_validation"]["pass"]: result["status"] = "PARTIAL"
    (args.output/"result.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)
    return 0 if result["status"] == "PASS" else 1

def validate_rd_records(output, group):
    import numpy as np
    records, failures = [], []
    for path in sorted(output.glob("recordings/deadline_bs/**/metadata.json")):
        meta = json.loads(path.read_text())
        if meta.get("record_kind") != "sensing_batch":
            continue
        try:
            artifact = meta["artifacts"]["rd_complex"]
            rd = np.load(path.parent / artifact["path"], allow_pickle=False)
            symbols = meta["sensing"]["selected_symbol_indices"]
            plan = meta.get("power_control", {})
            assert meta["status"] == "complete"
            assert rd.shape == (100, 1024) and np.isfinite(rd).all()
            assert len(symbols) == 100 and np.all(np.diff(symbols) == 20)
            if group != "Q":
                assert plan.get("plan_id") and min(symbols)//100 >= plan["activation_frame"]
            peak = tuple(int(x) for x in np.unravel_index(np.abs(rd).argmax(), rd.shape))
            # A 40 m stationary simulated target: 40 / (c / (2 Fs)).
            expected_range_bin = 40 * 2 * meta["ofdm"]["sample_rate_hz"] / 299792458
            assert min(peak[0], 100-peak[0]) <= 1 and abs(peak[1]-expected_range_bin) <= 1
            records.append(dict(path=str(path.relative_to(output)), plan_id=plan.get("plan_id"),
                                first_symbol=symbols[0], shape=list(rd.shape), peak=list(peak)))
        except (KeyError, OSError, ValueError, AssertionError) as exc:
            failures.append(dict(path=str(path.relative_to(output)), error=type(exc).__name__+": "+str(exc)))
    stats = json.loads((output/"recordings/deadline_bs/recorder_stats.json").read_text())
    clean = all(stats[k] == 0 for k in ("frames_not_submitted", "frames_dropped_queue_full",
                                      "writer_failures", "events_dropped_queue_full"))
    return {"pass": len(records) >= 2 and not failures and clean,
            "records": records, "failures": failures, "recorder_stats": stats}

if __name__ == "__main__":
    raise SystemExit(main())
