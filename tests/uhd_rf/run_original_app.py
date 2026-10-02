#!/usr/bin/env python3
"""Run official V1.2 or the current BS/UE binaries through the RF audit module."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import time
import yaml

REVISION = "d3cdb0d1fa57d4b70b27aa4a95dcbc7491d0dcb6"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(repo, *args):
    return subprocess.check_output(["git", "-c", "safe.directory=" + str(repo),
                                    "-C", str(repo), *args], text=True).strip()


def config_for(repo, role, duplex, sensing, serial, current=False, frequency_hz=2_400_000_000):
    template = (f"{role}_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml" if current
                else f"{role}_X310_Duplex.yaml")
    config = yaml.safe_load((repo / "config" / template).read_text())
    config["radio"]["radio_backend"] = "uhd"
    if current:
        config["power_control"] = dict(enabled=False, optimizer_enabled=False, dynamic_enabled=False)
    config["rf_sampling"]["sample_rate"] = 30_720_000
    config["rf_sampling"]["bandwidth"] = 30_720_000
    config["usrp_device"]["device_args"] = "type=openisac_rf_test,serial=" + serial
    for section in ("clock_time", "usrp_device"):
        if section in config:
            config[section]["clock_source"] = "internal"
            config[section]["time_source"] = "internal"
    config["downlink"]["center_freq"] = frequency_hz
    config["uplink"]["enabled"] = duplex
    config["uplink"]["duplex_mode"] = "tdd"
    config["uplink"]["rx_agc_enable"] = False
    config["rf_sampling"]["rx_agc_enable"] = False
    config["logging"]["default_level"] = "info"
    for key, value in config.get("cpu_cores", {}).items():
        if key in ("affinity_mode", "reserved_physical_cores"):
            continue
        config["cpu_cores"][key] = [-1 for _ in value] if isinstance(value, list) else -1
    for key in config.get("network_output", {}):
        if key.endswith("_ip"):
            config["network_output"][key] = "127.0.0.1"
    if role == "BS":
        config["sensing"]["rx_channel_count"] = 1 if sensing else 0
        config["sensing"]["rx_channels"] = (config["sensing"]["rx_channels"] if current and sensing else [{
            "usrp_channel": 0, "device_args": "", "clock_source": "", "time_source": "",
            "wire_format": "sc16", "rx_gain": 10, "alignment": 0, "rx_antenna": "RX2",
            "rx_cpu_core": -1, "processing_cpu_core": -1,
        }] if sensing else [])
        config["sensing"]["backend_processing_enabled"] = False
        config["network_output"]["mono_sensing_output_enabled"] = False
    if current:
        # Preserve RF/sync settings, while keeping this initialization-only run
        # entirely inside the virtual device and loopback network.
        config["offline_recorder"] = {"enable": False}
        def virtualize(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key.endswith("device_args"):
                        value[key] = ("type=openisac_rf_test,serial=" + serial) if item else ""
                    elif key in ("rx_cpu_core", "processing_cpu_core"):
                        value[key] = -1
                    else:
                        virtualize(item)
            elif isinstance(value, list):
                for item in value:
                    virtualize(item)
        virtualize(config)
    return config


def main():
    parser = argparse.ArgumentParser()
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--original", type=Path)
    source_group.add_argument("--current", type=Path, help="current workspace with N310 recording templates")
    parser.add_argument("--build-source", type=Path,
                        help="required with --current; compare every runtime source with the build checkout")
    parser.add_argument("--binaries", type=Path, required=True)
    parser.add_argument("--module", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=8)
    parser.add_argument("--frequency-hz", type=float, default=2_400_000_000,
                        help="requested TDD TX/RX carrier frequency for the virtual device")
    parser.add_argument("--reset-mode", choices=("none", "bandwidth", "both"), default="both",
                        help="none runs normal initialization with all injected faults disabled")
    args = parser.parse_args()
    if not 10e6 <= args.frequency_hz <= 6e9:
        parser.error("--frequency-hz must be within the virtual device range of 10 MHz to 6 GHz")
    if args.frequency_hz != 2_400_000_000 and args.reset_mode != "none":
        parser.error("carrier sweeps require --reset-mode none; fault-control expectations use 2.4 GHz")
    repo, binaries, module, output = [p.resolve() for p in
                                      (args.original or args.current, args.binaries, args.module, args.output)]
    revision = git(repo, "rev-parse", "HEAD")
    current = args.current is not None
    if not current and (revision != REVISION or git(repo, "status", "--porcelain", "--untracked-files=no")):
        raise RuntimeError("Expected clean official V1.2 checkout")
    build_source_hashes = {}
    if current:
        if args.reset_mode != "none" or args.build_source is None:
            parser.error("--current requires --reset-mode none and --build-source")
        build_source = args.build_source.resolve()
        cache = (binaries / "CMakeCache.txt").read_text()
        if f"CMAKE_HOME_DIRECTORY:INTERNAL={build_source}\n" not in cache:
            raise RuntimeError("Build directory does not identify the provided source checkout")
        files = [repo / "CMakeLists.txt"]
        for directory in ("src", "include"):
            files.extend(p for p in (repo / directory).rglob("*") if p.is_file())
        for path in sorted(files):
            relative = path.relative_to(repo)
            built_path = build_source / relative
            if not built_path.is_file() or sha(path) != sha(built_path):
                raise RuntimeError(f"Current source differs from build source: {relative}")
            build_source_hashes[str(relative)] = sha(path)
    # Original LDPCCodec resolves assets relative to executable_dir/../.
    # External build directories therefore need the original public assets here.
    for name in ("LDPC_504_1008.alist", "LDPC_504_1008G.alist", "PEGReg504x1008_Gen.alist"):
        destination = binaries.parent / name
        if not destination.exists():
            destination.symlink_to(repo / name)
        if sha(destination) != sha(repo / name):
            raise RuntimeError(f"Conflicting original LDPC asset: {destination}")
    output.mkdir(parents=True, exist_ok=True)
    report = {"application": "current" if current else "official_v1.2",
              "source_revision": revision,
              "original_revision": None if current else REVISION,
              "original_clean": None if current else True,
              "build_source_sha256": build_source_hashes,
              "binary_sha256": {role: sha(binaries / role) for role in ("BS", "UE")},
              "source_sha256": {name: sha(repo / "src" / name) for name in
                                ("BS.cpp", "UE.cpp", "SensingChannel.cpp", "UhdBackend.cpp")},
              "module_sha256": sha(module), "reset_mode_selection": args.reset_mode,
              "requested_frequency_hz": args.frequency_hz,
              "uhd_version": subprocess.check_output(["uhd_config_info", "--version"], text=True).strip(),
              "cases": [], "test_completed": False,
              "scope": "complete BS/UE startup and loops; virtual RFIC; zero RX IQ; no over-air link"}
    specs = [("bs_sensing", "BS", False, True), ("bs_duplex", "BS", True, False),
             ("ue_downlink_only", "UE", False, False), ("ue_duplex", "UE", True, False)]
    if current:
        specs.append(("bs_recording_template", "BS", True, True))
    for name, role, duplex, sensing in specs:
        for reset in (("none", "bandwidth") if args.reset_mode == "both" else (args.reset_mode,)):
            label = name + "_" + reset
            work = output / label
            work.mkdir(exist_ok=True)
            config = config_for(repo, role, duplex, sensing, label, current, args.frequency_hz)
            config_path = work / (role + ".yaml")
            config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
            audit_path = work / "rf_audit.jsonl"
            audit_path.write_text("", encoding="utf-8")
            env = dict(os.environ, UHD_MODULE_PATH=str(module),
                       OPENISAC_RF_AUDIT=str(audit_path), OPENISAC_RF_RESET_MODE=reset,
                       UHD_LOG_CONSOLE_LEVEL="info")
            command = [str(binaries / role)]
            (work / "invocation.json").write_text(json.dumps({"command": command,
                "cwd": str(work), "environment_overrides": {k: env[k] for k in
                 ("UHD_MODULE_PATH", "OPENISAC_RF_AUDIT", "OPENISAC_RF_RESET_MODE", "UHD_LOG_CONSOLE_LEVEL")}}, indent=2))
            started = time.monotonic()
            forced_kill = False
            with (work / "app.log").open("w") as log, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                proc = subprocess.Popen(command, cwd=work, env=env, stdin=subprocess.DEVNULL,
                                        stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                try:
                    while proc.poll() is None and time.monotonic() - started < args.seconds:
                        if role == "BS":
                            sock.sendto(bytes(range(256)) * 4,
                                        ("127.0.0.1", config["network_output"]["udp_input_port"]))
                        time.sleep(0.02)
                    if proc.poll() is None:
                        proc.send_signal(signal.SIGINT)
                    try:
                        proc.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        forced_kill = True
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait(timeout=5)
                finally:
                    if proc.poll() is None:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait(timeout=5)
            events = [json.loads(line) for line in audit_path.read_text().splitlines()]
            kinds = {event["event"] for event in events}
            latest = events[-1] if events else {}
            directions = (["tx", "rx"] if role == "BS" or duplex else ["rx"])
            frequencies = {d: {"requested_hz": config["downlink"]["center_freq"],
                               "actual_rf_hz": latest.get(d + "_rf", [None])[0],
                               "cached_rf_hz": latest.get(d + "_cached_rf", [None])[0],
                               "final_uhd_property_rf_hz": latest.get(d + "_property_rf", [None])[0],
                               "actual_dsp_hz": latest.get(d + "_dsp", [None])[0],
                               "final_uhd_property_dsp_hz": latest.get(d + "_property_dsp", [None])[0]}
                           for d in directions}
            correct = bool(events) and all(v["actual_rf_hz"] == v["requested_hz"]
                                           for v in frequencies.values())
            entered = ("rx_recv" in kinds and "rx_stream_created" in kinds
                       and (not (role == "BS" or duplex) or "tx_stream_created" in kinds)
                       and (role != "BS" or "tx_send" in kinds))
            expected_correct = reset == "none" or name == "ue_downlink_only"
            final_readback_correct = "final_readback" in kinds and all(
                v["final_uhd_property_rf_hz"] == v["requested_hz"] and
                v["final_uhd_property_dsp_hz"] == 0 and v["actual_dsp_hz"] == 0
                for v in frequencies.values())
            no_faults = all(event.get("resets") == 0 and
                           event.get("reset_enabled") is False and
                           event.get("rate_reset_enabled") is False and
                           event.get("tune_resets_gain") is False for event in events)
            accepted = (entered and proc.returncode == 0 and not forced_kill
                        and correct == expected_correct
                        and final_readback_correct
                        and (reset != "none" or no_faults)
                        and (reset == "none" or latest.get("resets", 0) > 0))
            entry = {"case": label, "role": role, "reset_mode": reset,
                     "returncode": proc.returncode, "forced_kill": forced_kill,
                     "elapsed_seconds": round(time.monotonic() - started, 3),
                     "entered_engine_loops": entered, "frequency_correct": correct,
                     "expected_frequency_correct": expected_correct, "accepted": accepted,
                     "final_readback_correct": final_readback_correct,
                     "all_injected_faults_disabled": no_faults,
                     "frequencies": frequencies, "final_state": latest,
                     "config_sha256": sha(config_path)}
            report["cases"].append(entry)
            (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
            print(f"{label}: RF={'PASS' if correct else 'FAIL'} loops={entered} "
                  f"exit={proc.returncode} expected_result={accepted}", flush=True)
            if not entered or proc.returncode != 0 or forced_kill:
                raise RuntimeError(f"Application startup/stop was incomplete: {work / 'app.log'}")
    if not current:
        report["original_clean"] = not git(repo, "status", "--porcelain", "--untracked-files=no")
    report["test_completed"] = (current or report["original_clean"]) and all(c["accepted"] for c in report["cases"])
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    raise SystemExit(0 if report["test_completed"] else 1)


if __name__ == "__main__":
    main()
