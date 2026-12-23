"""VMware software check: two-way TDD payloads plus mock BBox Lite switching."""

import argparse
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time

import yaml


ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "config" / "UplinkTest" / "bbox_lite_tdd"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--bs-config", type=Path, default=PROFILE / "BS.yaml")
    parser.add_argument("--ue-config", type=Path, default=PROFILE / "UE.yaml")
    parser.add_argument("--disable-measurement", action="store_true",
                        help="Use UDP payloads instead of the configured internal PRBS")
    parser.add_argument("--check-csi", action="store_true",
                        help="Shorten the CSI interval and require BS feedback reception")
    parser.add_argument("--sample-rate", type=float, default=3072000,
                        help="VMware-only simulated sample rate")
    parser.add_argument("--disable-sensing", action="store_true",
                        help="Exercise the communication path without sensing workload")
    parser.add_argument("--disable-sensing-output", action="store_true",
                        help="Keep sensing RX but suppress live sensing publication")
    parser.add_argument("--bbox-timeout-ms", type=int,
                        help="VMware-only mock bridge timeout override")
    parser.add_argument("--vm-fast-frame", action="store_true",
                        help="Use a 160-symbol, 60-ms frame for combined sensing/TDD simulation")
    args = parser.parse_args()
    args.build = args.build.resolve()
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    configs = {}
    session = f"bbox_tdd_{os.getpid()}"
    for role in ("BS", "UE"):
        source = args.bs_config if role == "BS" else args.ue_config
        cfg = yaml.safe_load(source.read_text(encoding="utf-8"))
        cfg["radio"]["radio_backend"] = "sim"
        if cfg["rf_sampling"]["sample_rate"] != args.sample_rate:
            cfg["rf_sampling"]["sample_rate"] = args.sample_rate
            cfg["rf_sampling"]["bandwidth"] = args.sample_rate
        if args.vm_fast_frame:
            if (abs(args.sample_rate - 3072000) > 1 or
                    cfg["ofdm_frame"]["fft_size"] != 1024 or
                    cfg["ofdm_frame"]["cp_length"] != 128):
                parser.error("--vm-fast-frame requires 3.072 MS/s, FFT 1024 and CP 128")
            cfg["ofdm_frame"].update(
                num_symbols=160,
                sensing_symbol_num=10,
                midframe_pilot_symbols=[8, 16, 24, 32],
            )
            cfg["uplink"].update(
                symbol_start=40, symbol_count=80,
                guard_symbols=40, dl_guard_symbols=40,
            )
            cfg["sensing"].update(
                doppler_fft_size=10,
                view_doppler_bins=10,
                symbol_stride=4,
            )
            if "optimizer_coherent_symbols" in cfg["power_control"]:
                cfg["power_control"]["optimizer_coherent_symbols"] = 10
            if "coherent_symbols" in cfg["power_control"]:
                cfg["power_control"]["coherent_symbols"] = 10
        if args.disable_sensing:
            cfg["sensing"]["rx_channel_count"] = 0
            cfg["sensing"]["rx_channels"] = []
        if args.disable_sensing_output:
            for channel in cfg["sensing"].get("rx_channels", []):
                channel["enable_sensing_output"] = False
            cfg["network_output"]["mono_sensing_output_enabled"] = False
        if args.bbox_timeout_ms is not None and "bbox_lite" in cfg["uplink"]:
            cfg["uplink"]["bbox_lite"]["switch_timeout_ms"] = args.bbox_timeout_ms
        if args.disable_measurement and "measurement" in cfg:
            cfg["measurement"]["measurement_enable"] = False
        if args.check_csi:
            cfg["power_control"]["csi_feedback_interval_frames"] = 8
            cfg["power_control"]["communication_csi_max_age_ms"] = 20000.0
        cfg["uplink"]["bs_dl_ul_timing_diff"] = 0
        cfg["uplink"]["ue_timing_advance"] = 0
        for channel in cfg.get("sensing", {}).get("rx_channels", []):
            channel["alignment"] = 0
        if not cfg["downlink"].get("timed_tdd_rx", False):
            cfg.setdefault("sync_tracking", {})["independent_clock_tracking"] = False
        cfg["simulation"] = dict(
            session=session, enable_comm_rx=True,
            enable_sensing_rx=bool(cfg.get("sensing", {}).get("rx_channel_count", 0)),
            enable_uplink=True, pacing_enabled=True, noise_power_dbfs=-80.0,
            ring_capacity_samples=1 << 22, max_chunk_samples=8192,
            control_port=0,
        )
        if args.check_csi:
            cfg["offline_recorder"].update(
                enable=True,
                output_dir=str(args.output / f"{role}_events"),
                dataset_id=f"bbox_csi_{session}_{role.lower()}",
                start_trigger="immediate",
                max_frames=0,
                save_raw_iq=False,
                save_grid=False,
                save_bits=False,
                save_channel=False,
                save_llr=False,
                save_rd=False,
            )
        else:
            cfg["offline_recorder"]["enable"] = False
        cfg["logging"]["modules"]["channelsim"] = "info"
        cfg["logging"]["modules"]["recovery"] = "warn"
        configs[role] = cfg
        (args.output / f"{role}.yaml").write_text(
            yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8"
        )

    env = dict(os.environ, OPENISAC_ASSET_DIR=str(ROOT), OMP_NUM_THREADS="1")
    ports = {
        "DL": configs["UE"]["network_output"]["udp_output_port"],
        "UL": configs["BS"]["network_output"]["udp_output_port"],
    }
    receivers = {}
    for direction, port in ports.items():
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", port))
        sock.setblocking(False)
        receivers[direction] = sock
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    processes = []
    logs = []
    received = {"DL": 0, "UL": 0}
    payloads = {"DL": b"BBOX_TDD_DOWNLINK" + bytes(range(128)),
                "UL": b"BBOX_TDD_UPLINK" + bytes(range(128))}
    try:
        bridge = str(ROOT / "scripts" / "bbox_lite_bridge.py")
        commands = [("BBoxBridge", [sys.executable, bridge, "--mock"])]
        bbox_one = configs["BS"]["uplink"].get("bbox_one", {})
        if bbox_one.get("enabled", False):
            commands.append(("BBoxOneBridge", [sys.executable, bridge, "--mock",
                "--device-model", "one", "--listen-port", str(bbox_one.get("bridge_port", 19029))]))
        commands += [
            ("ChannelSimulator", [str(args.build / "ChannelSimulator")]),
            ("BS", [str(args.build / "BS")]),
            ("UE", [str(args.build / "UE")]),
        ]
        for name, command in commands:
            log = (args.output / f"{name}.log").open("wb")
            logs.append(log)
            processes.append(subprocess.Popen(
                command, cwd=args.output, stdout=log, stderr=subprocess.STDOUT, env=env
            ))
            time.sleep(0.8)
        start = time.monotonic()
        next_send = start
        while time.monotonic() - start < args.seconds:
            if any(proc.poll() is not None for proc in processes):
                raise RuntimeError("process exited early; inspect output logs")
            if time.monotonic() >= next_send:
                sender.sendto(payloads["DL"], ("127.0.0.1", configs["BS"]["network_output"]["udp_input_port"]))
                sender.sendto(payloads["UL"], ("127.0.0.1", configs["UE"]["network_output"]["udp_input_port"]))
                next_send += 0.1
            for direction, sock in receivers.items():
                try:
                    while True:
                        if sock.recv(65536) == payloads[direction]:
                            received[direction] += 1
                except BlockingIOError:
                    pass
            time.sleep(0.01)
    finally:
        for proc in reversed(processes):
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        for log in logs:
            log.close()
        sender.close()
        for sock in receivers.values():
            sock.close()
    bridge_log = (args.output / "BBoxBridge.log").read_text(encoding="utf-8")
    bs_log = (args.output / "BS.log").read_text(encoding="utf-8")
    dl_tune = re.search(r"Actual TX RF Freq: ([0-9.]+) Hz", bs_log)
    if dl_tune is None or abs(
            float(dl_tune.group(1)) - configs["BS"]["downlink"]["center_freq"]) > 1:
        raise SystemExit("BS downlink TX frequency mismatch")
    expected_ul_freq = configs["BS"]["uplink"].get(
        "rx_center_freq", configs["BS"]["downlink"]["center_freq"])
    ul_tune = re.search(r"Uplink RX channel (\d+) center=([0-9.eE+-]+)", bs_log)
    bs = configs["BS"]
    shared_rx = bs["sensing"].get("shared_tdd_rx", False)
    if bbox_one.get("enabled", False):
        default_device = bs["usrp_device"]["device_args"]
        tx_device = bs["downlink"].get("tx_device_args") or default_device
        shared_rx = any(
            ch["usrp_channel"] == bs["uplink"]["rx_channel"] and
            (ch.get("device_args") or bs["sensing"].get("rx_device_args") or default_device) == tx_device
            for ch in bs["sensing"].get("rx_channels", [])[:bs["sensing"]["rx_channel_count"]])
        one_log = (args.output / "BBoxOneBridge.log").read_text(encoding="utf-8")
        one_modes = re.findall(r"BBox One mode=(TX|RX)", one_log)
        if "TX" not in one_modes or one_modes[-1] != "RX":
            raise SystemExit("BS BBox One did not transmit and return to RX")
    if shared_rx:
        ul_tune = re.search(r"uplink receive enabled on RX ch (\d+) @ ([0-9.eE+-]+) Hz", bs_log)
    if (ul_tune is None or
            int(ul_tune.group(1)) != configs["BS"]["uplink"]["rx_channel"] or
            abs(float(ul_tune.group(2)) - expected_ul_freq) > 1):
        raise SystemExit("BS uplink RX channel/frequency mismatch")
    for channel in configs["BS"].get("sensing", {}).get("rx_channels", []):
        if shared_rx:
            pattern = rf"Shared TDD RX channel {channel['usrp_channel']} @ ([0-9.eE+-]+) Hz"
        else:
            pattern = rf"Sensing RX channel {channel['usrp_channel']} center=([0-9.eE+-]+)"
        match = re.search(pattern, bs_log)
        expected = channel.get("center_freq", configs["BS"]["downlink"]["center_freq"])
        if match is None or abs(float(match.group(1)) - expected) > 1:
            raise SystemExit("BS sensing RX channel/frequency mismatch")
    if args.check_csi:
        events = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (args.output / "BS_events").rglob("events.jsonl")
        )
        if "communication_csi_feedback_received_bs" not in events:
            raise SystemExit("BS did not accept UE downlink CSI feedback")
    if configs["UE"]["downlink"].get("timed_tdd_rx", False):
        ue_log = (args.output / "UE.log").read_text(encoding="utf-8")
        windows = re.findall(
            r"\[UE timed DL RX\] start_tick=(\d+) raw_samples=(\d+) next_tick=(\d+)", ue_log)
        summary = re.search(
            r"completed_windows=(\d+) raw_samples=(\d+) failed_windows=(\d+)", ue_log)
        ue = configs["UE"]
        symbol_samples = ue["ofdm_frame"]["fft_size"] + ue["ofdm_frame"]["cp_length"]
        dl_samples = ue["uplink"]["symbol_start"] * symbol_samples
        frame_samples = ue["ofdm_frame"]["num_symbols"] * symbol_samples
        # The clock tracker may scale both lengths by the estimated SRO.
        tolerance = max(1, int(frame_samples * ue.get("sync_tracking", {}).get(
            "clock_max_sro_ppm", 0.0) * 1e-6) + 1)
        if (summary is None or int(summary[1]) < 5 or int(summary[3]) != 0 or
                len(windows) < 5 or any(
                    abs(int(count) - dl_samples) > tolerance or
                    abs(int(next_tick) - int(start) - frame_samples) > tolerance
                    for start, count, next_tick in windows)):
            raise SystemExit("DL-only timed RX window validation failed; inspect UE.log")
        print(f"Timed DL RX windows={summary[1]}, raw samples={summary[2]}, failed={summary[3]}")
    modes = re.findall(r"BBox Lite mode=(TX|RX)", bridge_log)
    print(f"DL packets={received['DL']}, UL packets={received['UL']}, "
          f"BBox TX={bridge_log.count('mode=TX')}, RX={bridge_log.count('mode=RX')}")
    if (min(received.values()) == 0 or "TX" not in modes or modes[-1] != "RX" or
            any(a == b == "TX" for a, b in zip(modes, modes[1:]))):
        raise SystemExit("TDD simulation failed; inspect output logs")


if __name__ == "__main__":
    main()
