"""Bounded Linux BS/UE SNR sweep with exact UDP truth and actual viewer messages.

Only software radios are used. SNR control is ChannelSimulator's existing global
control (downlink AND monostatic RX); it is not CSI feedback from UE to BS.
Outputs include bounded wire-message tails for replay in the production Qt viewer.
"""
import argparse
from collections import deque
import json
import os
from pathlib import Path
import signal
import socket
import struct
import subprocess
import sys
import time
import zipfile

import numpy as np
import yaml
import zmq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from constellation_sim_smoke import make_configs
from scripts.constellation_stream import ConstellationState, decode_message
from scripts.sensing_runtime_protocol import (
    build_channel_sim_snr_command, build_channel_sim_snr_request,
    make_control_dealer, REQUEST_PACKET_STRUCT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--snrs", type=float, nargs="+", default=[40, 30, 25, 20, 15, 10, 0, -10, 40])
    parser.add_argument("--seconds", type=float, default=12)
    parser.add_argument("--settle-seconds", type=float, default=3)
    parser.add_argument("--drain-seconds", type=float, default=2)
    parser.add_argument("--packets-per-second", type=float, default=10)
    args = parser.parse_args()
    if args.seconds <= 0 or args.packets_per_second <= 0 or len(args.snrs) < 2:
        parser.error("positive duration/rate and at least two SNR points are required")
    args.output.mkdir(parents=True, exist_ok=False)
    bs, ue = make_configs(announce_only=True)
    for role, cfg in (("BS", bs), ("UE", ue)):
        cfg["simulation"].update(snr_control_enable=True, target_snr_db=40, noise_power_dbfs=-70)
        (args.output / f"{role}.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    env = dict(os.environ, OPENISAC_ASSET_DIR=str(ROOT), OMP_NUM_THREADS="1")
    ctx = zmq.Context.instance()
    sub = ctx.socket(zmq.SUB)
    sub.setsockopt(zmq.SUBSCRIBE, b"")
    sub.setsockopt(zmq.LINGER, 0)
    sub.connect(f"tcp://127.0.0.1:{ue['network_output']['constellation_port']}")
    control = make_control_dealer(f"tcp://127.0.0.1:{bs['simulation']['control_port']}")
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", ue["network_output"]["udp_output_port"]))
    receiver.setblocking(False)
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    state, tails = ConstellationState(), deque(maxlen=64)
    rows, processes, logs, errors = [], [], [], []
    expected, received, last_groups = {}, set(), {}
    body = np.random.default_rng(20260916).integers(0, 256, 1024, dtype=np.uint8).tobytes()
    body_array = np.frombuffer(body, dtype=np.uint8)
    bitcounts = np.array([i.bit_count() for i in range(256)])
    active = None
    last_message_at = None
    latest_tail = None
    sequence = 0

    def service():
        nonlocal last_message_at
        if any(p.poll() is not None for p in processes):
            raise RuntimeError("runtime process exited early")
        for _ in range(64):
            if not sub.poll(0):
                break
            parts = sub.recv_multipart()
            meta, _, groups = decode_message(parts)
            state.ingest(parts)
            tails.append(parts)
            last_message_at = time.monotonic()
            if active is not None:
                active["stream_messages"] += 1
            for group, samples in groups:
                cid = group["id"]
                key = (meta["session"], cid)
                if group["frame"] <= last_groups.get(key, -1):
                    continue
                last_groups[key] = group["frame"]
                if active is not None:
                    active["fresh_groups"] += 1
                    active["fresh_types"].add(cid)
                    if group["plan_id"] is not None:
                        active["plans"].add(group["plan_id"])
                    if cid == 1:
                        iq = (samples["i"] + 1j*samples["q"]) / np.sqrt(samples["power"])
                        ideal = (np.where(iq.real >= 0, 1, -1) + 1j*np.where(iq.imag >= 0, 1, -1)) / np.sqrt(2)
                        active["qpsk_distance_squared"] += float(np.sum(np.abs(iq-ideal)**2))
                        active["qpsk_points"] += len(iq)
        while True:
            try:
                packet = receiver.recv(65536)
            except BlockingIOError:
                break
            match = expected.get(packet)
            if match is not None:
                if packet not in received:
                    match["correct"] += 1
                    received.add(packet)
            elif active is not None:
                active["corrupt_outputs"] += 1
            if active is not None and len(packet) == 1032:
                # Conditional post-LDPC BER of returned body bytes; excludes
                # missing packets and the sequence header. Never call this BER
                # over all transmitted bits or decoder-success probability.
                active["returned_body_bits"] += 8192
                active["returned_body_bit_errors"] += int(bitcounts[np.bitwise_xor(
                    body_array, np.frombuffer(packet[8:], dtype=np.uint8))].sum())

    def pump(seconds, send=False):
        nonlocal sequence
        end, next_send = time.monotonic()+seconds, time.monotonic()
        while time.monotonic() < end:
            if send and time.monotonic() >= next_send:
                packet = struct.pack("!Q", sequence) + body
                sequence += 1
                expected[packet] = active
                active["sent"] += 1
                sender.sendto(packet, ("127.0.0.1", bs["network_output"]["udp_input_port"]))
                next_send = time.monotonic() + 1/args.packets_per_second
            service()
            time.sleep(.002)

    try:
        for name in ("ChannelSimulator", "UE", "BS"):
            log = (args.output / f"{name}.log").open("wb")
            logs.append(log)
            processes.append(subprocess.Popen([str(args.build.resolve()/name)], cwd=args.output,
                env=env, stdout=log, stderr=subprocess.STDOUT))
            time.sleep(.8)
        pump(8)
        for index, snr in enumerate(args.snrs):
            while control.poll(0):
                control.recv()
            control.send(build_channel_sim_snr_command(snr))
            control.send(build_channel_sim_snr_request())
            deadline, confirmed = time.monotonic()+3, False
            while time.monotonic() < deadline and not confirmed:
                service()
                if control.poll(20):
                    reply = control.recv()
                    if len(reply) == REQUEST_PACKET_STRUCT.size:
                        header, command, value = REQUEST_PACKET_STRUCT.unpack(reply)
                        confirmed = header == b"CTRL" and command == b"SNR " and value == round(snr*100)
            if not confirmed:
                raise RuntimeError(f"SNR {snr} command not confirmed")
            pump(args.settle_seconds)
            active = dict(index=index, target_snr_db=snr, sent=0, correct=0, corrupt_outputs=0,
                returned_body_bits=0, returned_body_bit_errors=0, stream_messages=0,
                fresh_groups=0, fresh_types=set(), plans=set(), qpsk_distance_squared=0., qpsk_points=0)
            rows.append(active)
            pump(args.seconds, send=True)
            # Capture while payload is still arriving; replay preserves previous
            # type snapshots when the current stage cannot confirm a header.
            latest_tail = list(tails)
            active["snapshot_stream_age_s"] = None if last_message_at is None else time.monotonic()-last_message_at
            with zipfile.ZipFile(args.output/f"stage_{index:02d}_wire.zip", "w", zipfile.ZIP_DEFLATED) as archive:
                for j, parts in enumerate(latest_tail):
                    for k, part in enumerate(parts):
                        archive.writestr(f"{j:03d}_{k}.bin", part)
            pump(args.drain_seconds)
            active["fresh_types"] = sorted(active["fresh_types"])
            active["plans"] = sorted(active["plans"])
            active["all_retained_types"] = sorted(state.histories)
            active["max_points"] = max((len(h.samples) for h in state.histories.values()), default=0)
            active["correct_delivery_ratio"] = active["correct"]/active["sent"] if active["sent"] else None
            active["returned_body_ber"] = active["returned_body_bit_errors"]/active["returned_body_bits"] if active["returned_body_bits"] else None
            active["qpsk_nearest_distance_rms"] = (active["qpsk_distance_squared"]/active["qpsk_points"])**.5 if active["qpsk_points"] else None
            print(json.dumps(active), flush=True)
            active = None
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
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
        for sock in (sub, control, receiver, sender):
            sock.close()
    bs_log = (args.output/"BS.log").read_text(errors="replace")
    ue_log = (args.output/"UE.log").read_text(errors="replace")
    for row in rows:
        # Also makes incomplete-run evidence JSON serializable.
        row["fresh_types"], row["plans"] = sorted(row["fresh_types"]), sorted(row["plans"])
        row["correct_delivery_ratio"] = row["correct"]/row["sent"] if row["sent"] else None
    report = dict(mode="monostatic_announcement_only", snr_scope="downlink_and_monostatic_rx",
        seconds_per_point=args.seconds, packets_per_second=args.packets_per_second,
        rf_uplink_enabled=bs["uplink"]["enabled"] or ue["uplink"]["enabled"],
        ack_count=bs_log.count("UE ACK accepted"), unknown_plan_warnings=ue_log.count("unknown plan tag="),
        errors=errors, exit_codes=[p.returncode for p in processes], points=rows)
    complete = not errors and len(rows) == len(args.snrs) and all(p.returncode == 0 for p in processes)
    report["pass_"] = bool(complete and not report["rf_uplink_enabled"] and report["ack_count"] == 0 and
        rows[0]["correct_delivery_ratio"] >= .95 and rows[-1]["correct_delivery_ratio"] >= .95 and
        min(r["correct_delivery_ratio"] for r in rows) <= .2 and
        any(r["corrupt_outputs"] > 0 and r["fresh_groups"] > 0 for r in rows))
    (args.output/"result.json").write_text(json.dumps(report, indent=2))
    print(json.dumps({k:v for k,v in report.items() if k != "points"}), flush=True)
    return 0 if report["pass_"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
