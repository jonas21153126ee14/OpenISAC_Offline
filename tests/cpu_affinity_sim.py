"""Linux software-radio CPU reservation + exact ordered UDP regression.

Only starts software BS/UE/ChannelSimulator in a NEW output directory. It never
changes system isolation or uses a physical radio. --recovery injects low SNR.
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
import sys
import time

import yaml

from constellation_sim_smoke import make_configs

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.sensing_runtime_protocol import (
    build_channel_sim_snr_command, build_channel_sim_snr_request,
    make_control_dealer, REQUEST_PACKET_STRUCT,
)


def cpu_list(text):
    result = set()
    if text == "none":
        return result
    for part in text.split(","):
        ends = [int(x) for x in part.split("-")]
        result.update(range(ends[0], ends[-1] + 1))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=("auto", "manual"), default="auto")
    parser.add_argument("--reserved", type=int, default=2)
    parser.add_argument("--seconds", type=float, default=8)
    parser.add_argument("--recovery", action="store_true")
    parser.add_argument("--target-snr", type=float, help="Enable per-block simulator SNR scaling (default: constant-gain AWGN)")
    parser.add_argument("--fixed", action="store_true", help="Exercise all 16 power-control constellations")
    parser.add_argument("--baseline", action="store_true", help="Compare an unmodified manual-mode binary; no reservation claim")
    args = parser.parse_args()
    if args.baseline and args.mode != "manual":
        parser.error("--baseline requires --mode manual")
    args.output.mkdir(parents=True, exist_ok=False)
    bs, ue = make_configs(legacy=not args.fixed)
    controlled_snr = args.recovery or args.target_snr is not None
    target_snr = 50 if args.target_snr is None else args.target_snr
    noise_dbfs = -70 if controlled_snr else -100
    allowed = sorted(os.sched_getaffinity(0))
    for name, cfg in (("BS", bs), ("UE", ue)):
        cfg["cpu_cores"].update(affinity_mode=args.mode, reserved_physical_cores=args.reserved)
        # Deliberately pin parent stages in manual mode. Empty worker lists must
        # then restore the launch mask, not inherit the collector's single CPU.
        # Auto must ignore all these explicit IDs, including reserved CPUs.
        cfg["cpu_cores"].update(main_cpu_core=allowed[-1],
            downlink_cpu_cores=(allowed * 4)[:4] if name == "BS" else (allowed * 8)[4:7])
        if name == "UE":
            cfg["cpu_cores"].update(demod_worker_cpu_cores=[], ldpc_worker_cpu_cores=[])
        cfg["simulation"].update(snr_control_enable=controlled_snr, target_snr_db=target_snr,
                                  noise_power_dbfs=noise_dbfs)
        (args.output / f"{name}.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    env = dict(os.environ, OPENISAC_ASSET_DIR=str(ROOT), OMP_NUM_THREADS="1")
    env.pop("OPENISAC_CPU_AFFINITY", None)
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", ue["network_output"]["udp_output_port"]))
    receiver.setblocking(False)
    control = make_control_dealer(f"tcp://127.0.0.1:{bs['simulation']['control_port']}")
    processes, logs, commands, phases, errors = {}, [], [], [], []
    expected, received, masks, samples, cpu_ticks = {}, set(), {}, {}, {}
    sequence, last_sequence, duplicates, out_of_order = 0, -1, 0, 0
    corrupt_examples = []
    active = None
    next_sample = 0
    body = bytes(range(256)) * 4

    def audit():
        for name in ("BS", "UE"):
            if name not in processes:
                continue
            log = (args.output / f"{name}.log").read_text(errors="replace")
            if name not in masks:
                match = re.search(r"\[CPU affinity\] mode=(\w+) allowed=(\S+) reserved=(\S+) application=(\S+)", log)
                if args.baseline:
                    masks[name] = dict(mode="baseline_manual", allowed=allowed, reserved=[], application=allowed)
                elif not match:
                    continue
                else:
                    masks[name] = dict(mode=match[1], allowed=sorted(cpu_list(match[2])),
                        reserved=sorted(cpu_list(match[3])), application=sorted(cpu_list(match[4])))
            plan = masks[name]
            for task in Path(f"/proc/{processes[name].pid}/task").iterdir():
                try:
                    actual = os.sched_getaffinity(int(task.name))
                    fields = (task / "stat").read_text().rsplit(")", 1)[1].split()
                except (FileNotFoundError, ProcessLookupError):
                    continue
                if not actual <= set(plan["application"]) or actual & set(plan["reserved"]):
                    raise RuntimeError(f"{name} TID {task.name} escaped CPU mask: {sorted(actual)}")
                entry = samples.setdefault(name, {}).setdefault(task.name,
                    dict(masks=[], observed_cpus=[], observations=0))
                values = sorted(actual)
                if values not in entry["masks"]:
                    entry["masks"].append(values)
                cpu = int(fields[36])
                if cpu not in entry["observed_cpus"]:
                    entry["observed_cpus"].append(cpu)
                entry["observations"] += 1
                tick = int(fields[11]) + int(fields[12])
                times = cpu_ticks.setdefault(name, {}).setdefault(task.name, [tick, tick])
                times[1] = tick

    def service():
        nonlocal next_sample, duplicates, out_of_order, last_sequence
        if any(p.poll() is not None for p in processes.values()):
            raise RuntimeError("Application exited early; inspect logs")
        while True:
            try:
                packet = receiver.recv(65536)
            except BlockingIOError:
                break
            if packet not in expected:
                if active is not None:
                    active["corrupt_outputs"] += 1
                    if len(corrupt_examples) < 5:
                        corrupt_examples.append(dict(phase=active["name"], length=len(packet), hex=packet.hex()))
                continue
            seq, phase = expected[packet]
            if packet in received:
                duplicates += 1
                continue
            received.add(packet)
            if seq <= last_sequence:
                out_of_order += 1
            last_sequence = seq
            phase["correct"] += 1
        if time.monotonic() >= next_sample:
            audit()
            next_sample = time.monotonic() + 0.1

    def pump(seconds, send=False):
        nonlocal sequence
        deadline, next_send = time.monotonic() + seconds, time.monotonic()
        while time.monotonic() < deadline:
            if send and time.monotonic() >= next_send:
                packet = struct.pack("!Q", sequence) + body
                expected[packet] = sequence, active
                sequence += 1
                active["sent"] += 1
                sender.sendto(packet, ("127.0.0.1", bs["network_output"]["udp_input_port"]))
                next_send = time.monotonic() + 0.04
            service()
            time.sleep(0.002)

    def snr(value):
        while control.poll(0):
            control.recv()
        control.send(build_channel_sim_snr_command(value))
        control.send(build_channel_sim_snr_request())
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            service()
            if control.poll(20):
                reply = control.recv()
                if len(reply) == REQUEST_PACKET_STRUCT.size:
                    header, command, applied = REQUEST_PACKET_STRUCT.unpack(reply)
                    if (header, command, applied) == (b"CTRL", b"SNR ", round(value * 100)):
                        return
        raise RuntimeError(f"SNR {value} not confirmed")

    try:
        for name in ("ChannelSimulator", "UE", "BS"):
            log = (args.output / f"{name}.log").open("wb")
            logs.append(log)
            command = [str(args.build.resolve() / name)]
            commands.append(command)
            processes[name] = subprocess.Popen(command, cwd=args.output, env=env,
                                               stdout=log, stderr=subprocess.STDOUT)
            time.sleep(0.8)
        pump(6)
        for index in range(2 if args.recovery else 1):
            active = dict(name="initial" if index == 0 else "recovered", snr_db=target_snr if controlled_snr else None,
                          sent=0, correct=0, corrupt_outputs=0)
            phases.append(active)
            pump(args.seconds, send=True)
            pump(2)
            active = None
            if args.recovery and index == 0:
                snr(-30)
                pump(6)
                snr(target_snr)
                pump(6)
    except Exception as error:
        errors.append(str(error))
    finally:
        for p in reversed(list(processes.values())):
            if p.poll() is None:
                p.send_signal(signal.SIGINT)
        for p in processes.values():
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        for log in logs:
            log.close()
        sender.close()
        receiver.close()
        control.close(linger=0)
    text = {name: (args.output / f"{name}.log").read_text(errors="replace") for name in processes}
    worker_match = re.search(r"UE demod_workers=(\d+) ldpc_workers=(\d+)", text.get("UE", ""))
    events = {name: {key: content.count(key) for key in (
        "queue full", "UNDERFLOW", "OVERFLOW", "TX blank frame injected", "[delay_track] RESET",
        "dropping completed demod result", "dropping decoded LDPC result", "Sync found")}
        for name, content in text.items()}
    reset_count = events.get("UE", {}).get("[delay_track] RESET", 0)
    for phase in phases:
        phase["delivery_ratio"] = phase["correct"] / max(1, phase["sent"])
    affinity_pass = (not errors and len(masks) == 2 and all(samples.get(n) for n in ("BS", "UE"))
        and all(p.returncode == 0 for p in processes.values()) and (worker_match is not None or args.baseline))
    payload_pass = (bool(phases) and all(p["sent"] >= 20 and p["delivery_ratio"] >= .95
        and p["corrupt_outputs"] == 0 for p in phases) and duplicates == 0 and out_of_order == 0)
    recovery_pass = not args.recovery or (len(phases) == 2 and reset_count > 0)
    passed = affinity_pass and payload_pass and recovery_pass
    report = dict(pass_=passed, software_only=True, baseline=args.baseline, commands=commands, mode=args.mode,
        affinity_pass=affinity_pass, payload_pass=payload_pass, recovery_pass=recovery_pass,
        sample_rate=2_000_000, snr_db=target_snr if controlled_snr else None,
        snr_control_enabled=controlled_snr, noise_power_dbfs=noise_dbfs,
        injected_snr_db=-30 if args.recovery else None,
        reserved_physical_cores=args.reserved, launch_cpus=allowed, masks=masks,
        workers=list(map(int, worker_match.groups())) if worker_match else None,
        phases=phases, duplicates=duplicates, out_of_order=out_of_order, corrupt_examples=corrupt_examples,
        events=events, errors=errors, exit_codes={n: p.returncode for n, p in processes.items()},
        threads=samples, cpu_ticks=cpu_ticks)
    (args.output / "result.json").write_text(json.dumps(report, indent=2))
    print(json.dumps({k: v for k, v in report.items() if k not in ("threads", "cpu_ticks", "corrupt_examples")}))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
