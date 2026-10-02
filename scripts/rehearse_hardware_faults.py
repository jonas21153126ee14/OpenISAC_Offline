#!/usr/bin/env python3
"""Bounded Linux software-radio fault rehearsal; never starts a UHD backend.

Scenarios are synthetic stress inputs, not measured N310 specifications or an
SNR/Pd performance sweep. Each invocation requires a new output directory.
"""
import argparse
import copy
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import numpy as np
import yaml

if __package__:
    from . import experiment_20260922 as experiment
    from .rf_sensing_experiment import plan_matches, range_profile
else:
    import experiment_20260922 as experiment
    from rf_sensing_experiment import plan_matches, range_profile

ROOT = Path(__file__).resolve().parents[1]
C = 299792458.0
CASES = {
    "baseline_Q": ("Q", {}),
    "baseline_D": ("D", {}),
    "snr10_Q": ("Q", {"snr": 10}),
    "snr10_D": ("D", {"snr": 10}),
    "snr0_Q": ("Q", {"snr": 0}),
    "snr0_D": ("D", {"snr": 0}),
    "clock_thermal": ("D", {"clock": "thermal", "count": 1000}),
    "clock_stress": ("D", {"clock": "stress", "count": 1000}),
    "multipath_inside_cp": ("D", {"echo_delay": 64}),
    "multipath_outside_cp": ("D", {"echo_delay": 160}),
    "multipath_severe": ("D", {"echo_delay": 512, "echo_gain_db": -17.5}),
    "weak_echo": ("D", {"echo_attenuation_db": 90}),
    "alignment_error": ("D", {"alignment": 16}),
    "strong_leakage": ("D", {"leakage": True}),
    "cpu_constrained": ("D", {"one_bs_cpu": True}),
    "wrong_cp": ("D", {"wrong_cp": True, "guard_only": True}),
    "wrong_plan": ("D", {"wrong_plan": True, "guard_only": True}),
    "recording_path_file": ("D", {"blocked_output": True, "guard_only": True}),
}


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def selected_cpu():
    groups = {}
    for cpu in sorted(os.sched_getaffinity(0)):
        topology = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
        key = tuple((topology / name).read_text().strip()
                    for name in ("physical_package_id", "core_id"))
        groups.setdefault(key, []).append(cpu)
    available = list(groups.values())
    if len(available) < 3:
        raise ValueError("CPU stress needs at least 3 physical cores to reserve 2")
    return available[2][0]


def prepare(directory, name, group, options, seed):
    command = [sys.executable, "-B", str(ROOT / "scripts/prepare_rf_sensing_run.py"),
        "--bs-base", str(ROOT / "config/BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml"),
        "--ue-base", str(ROOT / "config/UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml"),
        "--output", str(directory), "--run-id", name, "--group", group,
        "--tx-gain", "0", "--bs-rx-gain", "10", "--ue-rx-gain", "10",
        "--alignment", "0", "--cpis", "8", "--diagnostic-iq"]
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
    sample_rate = 61440000
    simulation = yaml.safe_load((ROOT / "config/BS_Sim_Record.yaml").read_text(encoding="utf-8"))["simulation"]
    simulation.update(session="rehearsal_" + directory.parent.name + "_" + name,
        enable_comm_rx=True, enable_sensing_rx=True, enable_uplink=False,
        pacing_enabled=True, noise_power_dbfs=-70., noise_seed=seed,
        snr_control_enable=True, sensing_snr_control_enable=False,
        target_snr_db=options.get("snr", 40), cfo_hz=0., sample_rate_offset_ppm=0.,
        independent_clocks=False, timing_offset_samples=0, control_port=10002,
        comm_multipath_taps=[dict(delay_samples=0, gain_db=-17.5, phase_deg=0)],
        targets=[dict(range_m=C*delay/(2*sample_rate), velocity_mps=0, gain_db=gain, angle_deg=0)
                 for delay, gain in ((8, -6), (20, -26))], bistatic_targets=[])
    if "echo_delay" in options:
        simulation["comm_multipath_taps"].append(dict(delay_samples=options["echo_delay"],
            gain_db=options.get("echo_gain_db", -20.5), phase_deg=90))
    for target in simulation["targets"]:
        target["gain_db"] -= options.get("echo_attenuation_db", 0)
    if options.get("leakage"):
        simulation["targets"].append(dict(range_m=0, velocity_mps=0, gain_db=14, angle_deg=0))
    if options.get("clock"):
        stress = options["clock"] == "stress"
        simulation.update(independent_clocks=True, bs_clock_offset_ppm=-20. if stress else -1.,
            ue_clock_offset_ppm=20. if stress else 1.0833333333,
            bs_clock_drift_ppm_per_s=.002, ue_clock_drift_ppm_per_s=-.003,
            bs_clock_wander_ppm=.25, ue_clock_wander_ppm=.35,
            clock_wander_period_s=20., clock_seed=seed, ue_time_offset_s=12.5,
            ue_rx_start_offset_samples=20480, initial_phase_rad=.7)
    for role in ("BS", "UE"):
        path = directory / (role + ".yaml")
        cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
        cfg["radio"] = dict(radio_backend="sim")
        cfg["simulation"] = copy.deepcopy(simulation)
        if role == "UE":
            # Oscillator/channel truth is not passed to receiver DSP.
            cfg["simulation"] = dict(session=simulation["session"],
                independent_clocks=simulation["independent_clocks"],
                ue_rx_start_offset_samples=simulation.get("ue_rx_start_offset_samples", 0))
        cfg["uplink"]["bs_dl_ul_timing_diff" if role == "BS" else "ue_timing_advance"] = -10
        cfg["offline_recorder"]["dataset_id"] = name + "_" + role.lower()
        cfg["logging"]["modules"].update(sync="info", sensing="info", demod="info", channelsim="info")
        if role == "BS":
            cfg["sensing"]["rx_channels"][0].update(alignment=options.get("alignment", 0),
                                                    rx_cpu_core=-1, processing_cpu_core=-1)
            if options.get("one_bs_cpu"):
                cpu = selected_cpu()
                cfg["cpu_cores"].update(affinity_mode="manual", main_cpu_core=cpu,
                                        downlink_cpu_cores=[cpu]*4, uplink_cpu_cores=[])
                cfg["sensing"]["rx_channels"][0].update(rx_cpu_core=cpu, processing_cpu_core=cpu)
        else:
            cfg["sensing"]["rx_channel_count"] = 0
            if options.get("wrong_cp"):
                cfg["ofdm_frame"]["cp_length"] = 64
            if options.get("wrong_plan"):
                cfg["power_control"]["constellations"] = ["16QAM"]*1024
        if options.get("blocked_output"):
            cfg["offline_recorder"]["output_dir"] = "./not_a_directory"
        path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    if options.get("blocked_output"):
        (directory / "not_a_directory").write_text("Synthetic output-path fault; not a disk fill.\n")
    write_json(directory / "preparation.json", dict(mode=name, backend="sim", group=group,
        fault_options=options, noise_seed=seed, physical_hardware="NOT_RUN"))


def audit(directory, group):
    result = json.loads((directory / "run_result.json").read_text())
    cfg = yaml.safe_load((directory / "BS.yaml").read_text())
    profiles, blocks, generations, plans = [], [], [], []
    invalid = 0
    for path in sorted(directory.glob("recordings/**/roles/bs_monostatic_rx*/frames/*/metadata.json")):
        md = json.loads(path.read_text())
        artifact = md.get("artifacts", {}).get("sensing_channel_pre_mti")
        if not artifact:
            continue
        values = np.load(path.parent / artifact["path"])
        if values.shape != (100, 1024) or not np.isfinite(values).all():
            invalid += 1
            continue
        profiles.append(range_profile(np.fft.ifftshift(values, axes=-1)))
        blocks.append(md["sensing"]["selected_symbol_indices"])
        generations.append(md["identity"]["generation"])
        plans.append(plan_matches(md.get("power_control", {}), cfg, dict(group=group, dynamic=False)))
    contiguous = bool(blocks) and all(len(b) == 100 and np.all(np.diff(b) == 20) for b in blocks)
    contiguous &= all(a[-1]+20 == b[0] for a,b in zip(blocks, blocks[1:]))
    log_patterns = dict(error=r'\[ERROR\]', reset=r'reset', beyond_cp=r'err_beyond_cp',
        blank_frame=r'TX blank frame', overflow=r'overflow|queue.*full|intermediate buffer full',
        unknown_plan=r'unknown plan tag')
    log_counts, log_samples = {}, {}
    for role in ("BS", "UE", "ChannelSimulator"):
        text = (directory / (role + ".log")).read_text(errors="replace") if (directory / (role + ".log")).exists() else ""
        for label, pattern in log_patterns.items():
            lines = [line for line in text.splitlines() if re.search(pattern, line, re.I)]
            if lines:
                log_counts[role + ":" + label] = len(lines)
                log_samples[role + ":" + label] = lines[:3]
    item = dict(group=group, result=result, complete_cpis=len(profiles), invalid_cpis=invalid,
        contiguous_cpis=bool(contiguous), generations=sorted(set(generations)),
        plan_vectors_match=bool(plans) and all(plans), observed_log_line_counts=log_counts,
        observed_log_samples=log_samples)
    if profiles:
        power = np.mean(np.abs(profiles)**2, axis=0)
        peak = int(np.argmax(power))
        signed = peak if peak < 512 else peak-1024
        item.update(main_peak_delay_samples=signed, main_peak_range_m=signed*C/(2*cfg["rf_sampling"]["sample_rate"]),
                    strong_target_delay_samples=8, peak_bias_vs_strong_target_samples=signed-8,
                    per_cpi_peak_delay_samples=[int(i) if i < 512 else int(i)-1024
                                               for i in np.argmax(np.abs(profiles), axis=1)])
    item["communication_ok"] = result.get("traffic_pass", False)
    item["recording_ok"] = result.get("recording_loss_free", False)
    item["sensing_capture_ok"] = len(profiles) == 8 and invalid == 0 and bool(contiguous) and all(plans) and len(set(generations)) == 1
    # Transport/capture health alone does not prove range accuracy or detection.
    item["range_peak_diagnostic_only"] = True
    item["transport_and_capture_ok"] = all(item[k] for k in ("communication_ok", "recording_ok", "sensing_capture_ok")) and not log_counts and not result.get("error")
    return item


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cases", nargs="+", choices=CASES, default=list(CASES))
    parser.add_argument("--seed", type=int, default=20261001)
    args = parser.parse_args()
    if sys.platform != "linux":
        parser.error("run on the Linux VMware guest")
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    summary = dict(scope="synthetic fault rehearsal, one seed; not hardware certification or performance inference",
                   build=str(args.build.resolve()), noise_seed=args.seed, cases={})
    for name in args.cases:
        group, options = CASES[name]
        directory = args.output / name
        prepare(directory, name, group, options, args.seed)
        print(json.dumps(dict(case=name, phase="start", injection=options)), flush=True)
        if options.get("guard_only"):
            proc = subprocess.run([sys.executable, str(ROOT / "scripts/preflight_recording.py"),
                str(directory / "BS.yaml"), str(directory / "UE.yaml"), "--launch-dir", str(directory)],
                capture_output=True, text=True)
            (directory / "preflight.log").write_text(proc.stdout+proc.stderr)
            item = dict(group=group, injection=options, guard_rejected=proc.returncode != 0,
                        preflight_exit_code=proc.returncode, binaries_started=False)
        else:
            arguments = argparse.Namespace(directory=directory, build=args.build, count=options.get("count", 200),
                interval=.02, drain_seconds=3., allow_unsynchronized_ue=True)
            code = experiment.sim_run(arguments)
            item = audit(directory, group)
            item.update(injection=options, runner_exit_code=code)
        summary["cases"][name] = item
        summary["rehearsal_checks_pass"] = all(
            row["guard_rejected"] if "guard_rejected" in row else
            (row["transport_and_capture_ok"] if case.startswith("baseline_") else
             not row["result"].get("error") and row["result"].get("dl", {}).get("sent", 0) > 0)
            for case, row in summary["cases"].items())
        write_json(directory / "fault_assessment.json", item)
        write_json(args.output / "summary.json", summary)
        print(json.dumps(dict(case=name, phase="complete", guard_rejected=item.get("guard_rejected"),
            transport_and_capture_ok=item.get("transport_and_capture_ok"), dl=item.get("result", {}).get("dl"),
            cpis=item.get("complete_cpis"), log_counts=item.get("observed_log_line_counts"))), flush=True)
    return 0 if summary["rehearsal_checks_pass"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
