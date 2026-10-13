"""Full artifact recording integration test. Software radio ONLY; no RF claims."""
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
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from constellation_sim_smoke import make_configs
from prepare_channel_capture import configure_pair, prepare
from check_recording import inspect_recording
from recording_contract import inspect_inputs
from offline_analysis_common import discover_dataset_roots


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--build", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--fixed16", action="store_true")
    p.add_argument("--seconds", type=float, default=16)
    args = p.parse_args()
    args.output = args.output.resolve()
    prepare(args.output, "fixture", frames=128, raw_batches=1024)
    bs, ue = make_configs(legacy=not args.fixed16)
    plans = [copy.deepcopy(cfg["power_control"]) for cfg in (bs, ue)]
    sensing = yaml.safe_load((ROOT / "config/BS_Sim_Record.yaml").read_text())["sensing"]
    bs["sensing"] = sensing
    for cfg in (bs, ue):
        cfg["simulation"].update(enable_sensing_rx=True, targets=[dict(range_m=300, velocity_mps=0, gain_db=-6, angle_deg=0)])
        cfg["ofdm_frame"].update(num_symbols=100, sensing_symbol_num=100)
        cfg["sensing"].update(range_fft_size=1024, doppler_fft_size=100, symbol_stride=20, symbol_offset=3)
    configure_pair(bs, ue, "fixture", 128, 1024)
    # Keep all source/codec snapshots produced by the real capture generator.
    for side, cfg, plan in zip(("BS", "UE"), (bs, ue), plans):
        original = yaml.safe_load((args.output / f"{side}.yaml").read_text())
        cfg["offline_recorder"]["yaml_snapshots"] = original["offline_recorder"]["yaml_snapshots"]
        if args.fixed16:
            cfg["power_control"] = plan
        # Exercise the new tap on the active clock correction path.
        cfg.setdefault("sync_tracking", {})["independent_clock_tracking"] = True
        (args.output / f"{side}.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    env = dict(os.environ, OPENISAC_ASSET_DIR=str(ROOT), OMP_NUM_THREADS="1")
    receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1", ue["network_output"]["udp_output_port"]))
    receiver.setblocking(False)
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    logs, procs, sent, received = [], [], [], []
    try:
        for binary in ("ChannelSimulator", "BS", "UE"):
            log = (args.output / f"{binary}.log").open("w")
            logs.append(log)
            procs.append(subprocess.Popen([str(args.build.resolve() / binary)], cwd=args.output, env=env, stdout=log, stderr=subprocess.STDOUT))
            time.sleep(.3)
        start = time.monotonic()
        while time.monotonic() - start < args.seconds:
            payload = b"capture-contract-" + len(sent).to_bytes(4, "big") + bytes(range(200))
            sender.sendto(payload, ("127.0.0.1", bs["network_output"]["udp_input_port"]))
            sent.append(payload.hex())
            try:
                while True:
                    received.append(receiver.recv(65536).hex())
            except BlockingIOError:
                pass
            time.sleep(.04)
    finally:
        # Stop producers before the simulator; allow each recorder to drain.
        for proc in procs[1:] + procs[:1]:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
                try:
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        for log in logs:
            log.close()
        sender.close()
        receiver.close()
    health = inspect_recording(args.output / "recordings")
    inputs = inspect_inputs(discover_dataset_roots(args.output / "recordings"))
    report = dict(scope="software recording verification, not N310", mode="fixed16" if args.fixed16 else "QPSK",
                  health=health, analysis_inputs=inputs, exit_codes=[p.returncode for p in procs],
                  sent=sent, received=received)
    report["pass"] = health["health_ok"] and inputs["ready"] and all(p.returncode == 0 for p in procs)
    (args.output / "verification.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(dict(pass_=report["pass"], inputs=inputs, exits=report["exit_codes"])))
    return 0 if report["pass"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
