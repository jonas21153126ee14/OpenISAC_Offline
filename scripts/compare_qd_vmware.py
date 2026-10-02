#!/usr/bin/env python3
"""Recorded Q/D comparison with independent empty-scene checks and paired seeds.

Builds receiver-matched, BER-constrained frozen plans through software radios only. Sensing
input SNR is relative to one measured QPSK TX calibration and a -40 dB path.
DL input SNR is controlled separately, identically for Q and D. No per-waveform
received-power normalization, dynamic updates, or physical radios are used.
"""
import argparse
import contextlib
import json
import math
from pathlib import Path
import sys
import subprocess

import numpy as np
import yaml

if __package__:
    from . import rehearse_hardware_faults as faults
    from . import rf_sensing_experiment as rf
    from .rf_sensing_statistics import calibrate_detector, evaluate_profiles, mean_ci, validate_detector
else:
    import rehearse_hardware_faults as faults
    import rf_sensing_experiment as rf
    from rf_sensing_statistics import calibrate_detector, evaluate_profiles, mean_ci, validate_detector

ROOT = Path(__file__).resolve().parents[1]
CELLS = np.arange(1, 128)
TARGETS = [dict(delay_samples=8, relative_power_db=0),
           dict(delay_samples=20, relative_power_db=-20)]
BER = 1e-4
PAYLOAD_GUARD = .95
SENSING_PHASE = 3


def payload_power(recording, allocation=None):
    """Unitary FFT of actual transmitted, CP-stripped payload IQ, in native order."""
    values = []
    fixed_controls = 0
    observations = 0
    receiver_costs = []
    actual_allocation = None if allocation is None else np.asarray(allocation, dtype=float).copy()
    snapshots = list(recording.glob("**/configs/BS.yaml"))
    if actual_allocation is not None and snapshots:
        # Comb pilots bypass the data modulator and always have unit energy.
        cfg = yaml.safe_load(snapshots[0].read_text())
        actual_allocation[cfg["ofdm_frame"]["pilot_positions"]] = 1.
    for meta in sorted(recording.glob("**/roles/bs_downlink_tx/frames/*/metadata.json")):
        md = json.loads(meta.read_text())
        artifact = md.get("artifacts", {}).get("tx_raw_iq")
        if not artifact:
            continue
        path = meta.parent/artifact["path"]
        iq = np.load(path) if path.suffix == ".npy" else np.fromfile(path, dtype="<c8")
        if not md.get("stream", {}).get("complete") or iq.size != 100*1152:
            raise ValueError("payload calibration requires complete 100-symbol frames")
        grid = np.fft.fft(iq.reshape(100, 1152)[np.arange(SENSING_PHASE,100,20), 128:], norm="ortho")
        power = abs(grid)**2
        base = 1024 * float(artifact["digital_scale"])**2
        expected = np.ones(1024) if actual_allocation is None else actual_allocation
        data_match = np.isclose(power/base, expected[None,:], rtol=2e-5, atol=2e-5)
        # Packet marker/mini-header QPSK is deliberately not power-loaded by the modem.
        control_match = np.isclose(power/base, 1., rtol=2e-5, atol=2e-5)
        if not np.all(data_match | control_match):
            raise ValueError("actual TX energy is neither configured data nor fixed QPSK control/pilot")
        fixed_controls += int(np.sum(~data_match & control_match))
        observations += power.size
        window = np.hamming(1024)/np.hamming(1024).mean()
        receiver_costs.extend(np.sum(window[None,:]**2/power, axis=1).tolist())
        values.append(base)
    if not values:
        raise ValueError("missing raw TX payload evidence")
    power = np.asarray(values)
    if not np.isfinite(power).all() or power.min() <= 0:
        raise ValueError("invalid actual payload power")
    return dict(minimum=float(power.min()), mean=float(power.mean()), maximum=float(power.max()),
                payload_symbols=len(power)*5, definition="unitary FFT unit-allocation energy; verified against recorded digital_scale",
                fixed_control_fraction=fixed_controls/observations,
                measured_tx_inverse_energy_cost=float(np.mean(receiver_costs)))


def make_plans(args, calibration):
    plan_path = args.output/"fair_plans.json"
    if plan_path.exists():
        return json.loads(plan_path.read_text())
    if args.command == "analyze":
        raise ValueError("analysis requires existing fair plans")
    n = 1024
    weights = (np.hamming(n)/np.hamming(n).mean())**2
    pilots = calibration["pilot_positions"]
    data = np.ones(n, dtype=bool)
    data[pilots] = False
    count = int(data.sum())
    payload_floor = calibration["payload_power"]["minimum"] * PAYLOAD_GUARD
    noise_abs = calibration["tx_power"] * 1e-4 / 10**(args.dl_snr/10)
    normalized_noise = noise_abs/(payload_floor*1e-4)
    plans = {}
    for group, allowed, policy in (("Q", [1], "uniform"), ("D", list(range(1,17)), "optimized")):
        fields = [count, 2, policy, len(allowed), *allowed, *([1.]*count), *weights[data], normalized_noise, BER]
        result = subprocess.run([str(args.build/"SensingExperimentPlan"), "--receiver-noise-weights"],
            input=" ".join(map(str, fields))+"\n", text=True, capture_output=True, check=True)
        plan = json.loads(result.stdout)
        pilot_floor = plan["ber_minimum_power"][0] if group == "Q" else plans["Q"]["ber_minimum_power"][pilots[0]]
        for key, default in (("ids",1), ("power",1.), ("ber_minimum_power",pilot_floor)):
            expanded = np.full(n, default)
            expanded[data] = plan[key]
            plan[key] = expanded.tolist()
        plan["predicted_weighted_objective"] += float(weights[~data].sum())
        plan["predicted_analytic_metric"] = 1/plan["predicted_weighted_objective"]
        plan["objective_definition"] = "sum_data(w^2*nu/power) + sum_fixed_pilots(w^2)"
        power = np.asarray(plan["power"])
        if (not np.isfinite(power).all() or len(power) != n or not np.isclose(power.mean(), 1, atol=1e-7)
                or power.max() > 4+1e-7 or np.any(power+1e-7 < plan["ber_minimum_power"])):
            raise ValueError("planner returned infeasible power/BER allocation")
        plans[group] = plan
    q, d = plans["Q"], plans["D"]
    if d["predicted_weighted_objective"] > q["predicted_weighted_objective"]+1e-7:
        raise ValueError("D lost the feasible Q baseline")
    plans.update(model="Hamming receiver extension of RF noise cost; no target-channel inverse weighting",
        fixed_unit_power_pilot_positions=pilots, optimized_data_subcarriers=count,
        ber_is_model_not_measured=True, payload_power_lower_bound=payload_floor,
        control_header_model="objective models data and fixed pilots; sporadic unit-power packet headers are checked in actual IQ, not optimized",
        common_dl_noise_power=noise_abs, normalization_guard=PAYLOAD_GUARD,
        predicted_D_minus_Q_snr_db=10*math.log10(q["predicted_weighted_objective"]/d["predicted_weighted_objective"]),
        planner_sha256=rf.sha(args.build/"SensingExperimentPlan"), calibration_sha256=calibration["sha256"])
    rf.write_json(plan_path, plans)
    return plans


def emit(value):
    print(json.dumps(value, allow_nan=False), flush=True)


def prepare(directory, group, seed, snr, cpis, calibration, dl_snr, raw=False, scene="strong_weak", plan=None):
    # The same leaf directory name gives each paired Q/D run identical payloads.
    if group == "D" and plan is None:
        raise ValueError("D requires a calibrated receiver-matched plan")
    # Start from the Q scaffold so the historical bundled D plan cannot leak into this protocol.
    faults.prepare(directory, directory.name, "Q", {}, seed)
    names = {r["id"]: r["name"] for r in json.loads((ROOT/
        "scripts/experiments/rf_sensing/catalog_and_provenance.json").read_text())["catalog"]}
    for role in ("BS", "UE"):
        path = directory / (role + ".yaml")
        cfg = yaml.safe_load(path.read_text())
        cfg["sensing"]["symbol_offset"] = SENSING_PHASE
        pc = cfg["power_control"]
        pc.update(plan_id=13000+ord(group)*10+2,
            optimizer_allowed_constellations=[names[i] for i in ([1] if group == "Q" else range(1,17))],
            optimizer_power_policy="uniform" if group == "Q" else "optimized",
            optimizer_ber_threshold=BER)
        if plan is not None:
            pc.update(constellations=[names[i] for i in plan["ids"]], power_linear=plan["power"],
                      optimizer_communication_noise=plan["communication_noise"])
        cfg["offline_recorder"].update(max_frames=cpis, save_raw_iq=raw and role == "BS")
        if role == "BS":
            sim = cfg["simulation"]
            reference = calibration["tx_power"] * 1e-4
            sim.update(snr_control_enable=False, sensing_snr_control_enable=False,
                noise_power_dbfs=10*math.log10(reference)-snr,
                comm_noise_power_dbfs=10*math.log10(reference)-dl_snr,
                comm_multipath_taps=[dict(delay_samples=0, gain_db=-40, phase_deg=0)],
                # An empty bistatic list means "reuse monostatic targets" in
                # ChannelSimulator. An explicit zero-gain path keeps DL fixed.
                bistatic_targets=[dict(range_m=0, velocity_mps=0, gain_db=-4000, angle_deg=0)],
                targets=[] if scene == "empty" else [dict(range_m=t["delay_samples"]*rf.C/(2*61440000),
                    velocity_mps=0, gain_db=-40+t["relative_power_db"], angle_deg=0) for t in TARGETS])
        else:
            cfg["downlink"]["equalizer_mag_floor"] = 1e-12
        path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    sheet_path = directory / "run_sheet.json"
    sheet = json.loads(sheet_path.read_text())
    if plan is not None:
        rf.write_json(directory/"applied_plan.json", plan)
    sheet.update(group=group, comparison_protocol="receiver_matched_QD_with_calibrated_BER",
                 plan_origin="calibrated RF receiver optimizer" if plan else "QPSK calibration baseline",
                 plan_sha256=rf.sha(directory/"applied_plan.json") if plan else None,
                 expected_cpis=cpis, backend="sim", alignment_status="known simulated zero alignment",
                 configuration_checks="software-radio adaptation; see preflight.log",
                 yaml_sha256={r: rf.sha(directory/(r+".yaml")) for r in ("BS", "UE")})
    rf.write_json(sheet_path, sheet)
    rf.write_json(directory / "preparation.json", dict(mode=directory.name, group=group,
        rate=2, snr_db=snr, communication_reference_snr_db=dl_snr, scene=scene,
        seed=seed, dynamic=False, expected_cpis=cpis,
        expected_plan_id=13000+ord(group)*10+2,
        fair_plan_sha256=rf.sha(directory/"applied_plan.json") if plan else None,
        require_payload_sensing_symbols=True, calibration_sha256=calibration.get("sha256"),
        qpsk_calibration=raw))


def point(args, split, group, seed, snr, cpis, calibration, scene):
    directory = args.output / split / f"snr{snr:g}" / group / f"seed{seed}"
    audit_file = directory / "rf_live_audit.json"
    if audit_file.exists():
        audit = json.loads(audit_file.read_text())
    else:
        if directory.exists():
            raise RuntimeError(f"incomplete prior run requires inspection: {directory}")
        directory.parent.mkdir(parents=True, exist_ok=True)
        prepare(directory, group, seed, snr, cpis, calibration, args.dl_snr,
                raw=split in ("tx_calibration", "plan_check"), scene=scene,
                plan=getattr(args, "plans", {}).get(group))
        with (directory / "runner.log").open("w") as handle, contextlib.redirect_stdout(handle):
            rf.run_live(argparse.Namespace(directory=directory, build=args.build,
                count=max(200, cpis*5), interval=.02, drain_seconds=3.))
        audit = json.loads(audit_file.read_text())
    expected = dict(group=group, seed=seed, snr_db=snr, scene=scene,
                    expected_cpis=cpis, communication_reference_snr_db=args.dl_snr,
                    calibration_sha256=calibration.get("sha256"))
    if any(audit.get(k) != v for k, v in expected.items()):
        raise ValueError(f"existing result does not match requested point: {directory}")
    emit(dict(split=split, group=group, seed=seed, sensing_input_snr_db=snr,
        valid=audit["valid"], failures=audit["failures"], cpis=audit["complete_cpis"],
        correct=audit["exact_correct_packets"], sent=audit["sent_packets"]))
    profiles = np.load(directory / "rf_profiles.npy") if (directory / "rf_profiles.npy").exists() else None
    return audit, profiles, directory


def metrics(profiles, noise, detector):
    signal = np.sqrt(np.maximum(np.mean(abs(profiles)**2, axis=0)-np.mean(abs(noise)**2, axis=0), 0))
    return evaluate_profiles(profiles, signal, noise, TARGETS, detector, CELLS,
                             rf.C/(2*61440000), gate=2)


def analyze(args, selected):
    blocks = {}
    invalid = []
    for path in args.output.glob("*/snr*/*/seed*/rf_live_audit.json"):
        split = path.parents[3].name
        if split not in ("calibration", "validation", "evaluation"):
            continue
        audit = json.loads(path.read_text())
        if not audit["valid"]:
            invalid.append(dict(path=str(path), failures=audit["failures"]))
            continue
        blocks[(split, audit["group"], audit["seed"])] = (audit, np.load(path.parent/"rf_profiles.npy"))
    rows, detectors = [], {}
    for group in ("Q", "D"):
        cal = [blocks[("calibration", group, seed+10000)][1] for seed in args.seeds
               if ("calibration", group, seed+10000) in blocks]
        val = [blocks[("validation", group, seed+20000)][1] for seed in args.seeds
               if ("validation", group, seed+20000) in blocks]
        if len(cal) != len(args.seeds) or len(val) != len(args.seeds):
            continue
        detector = calibrate_detector(np.concatenate(cal), CELLS, .001)
        validation = validate_detector(cal, val, CELLS, detector)
        detectors[group] = dict(**detector, validation=validation)
        for seed in args.seeds:
            target = blocks.get(("evaluation", group, seed))
            noise = blocks.get(("validation", group, seed+20000))
            if target is None or noise is None:
                continue
            audit, profiles = target
            result = metrics(profiles, noise[1], detector)
            rows.append(dict(group=group, seed=seed, **result,
                packet_error_ratio=audit["packet_error_ratio"],
                byte_exact_goodput_mbps=audit["byte_exact_goodput_mbps"],
                mean_tx_sample_power=audit["mean_tx_sample_power"],
                correct_packets=audit["exact_correct_packets"], sent_packets=audit["sent_packets"]))
    comparisons = {}
    groups = {g: {r["seed"]: r for r in rows if r["group"] == g} for g in ("Q", "D")}
    pair_seeds = sorted(groups["Q"].keys() & groups["D"].keys())
    for field in ("packet_error_ratio", "byte_exact_goodput_mbps"):
        comparisons[field] = mean_ci([groups["D"][s][field]-groups["Q"][s][field] for s in pair_seeds])
    for target in (0, 1):
        for field in ("pd", "range_rmse_m", "output_snr_db"):
            diffs = []
            for seed in pair_seeds:
                q, d = (groups[g][seed]["targets"][target][field] for g in ("Q", "D"))
                if q is not None and d is not None:
                    diffs.append(d-q)
            comparisons[f"target{TARGETS[target]['delay_samples']}_{field}"] = mean_ci(diffs)
    summaries = {}
    for group in ("Q", "D"):
        subset = list(groups[group].values())
        summaries[group] = dict(valid_seeds=len(subset),
            correct_packets=sum(r["correct_packets"] for r in subset),
            sent_packets=sum(r["sent_packets"] for r in subset),
            packet_error_ratio=mean_ci([r["packet_error_ratio"] for r in subset]),
            byte_exact_goodput_mbps=mean_ci([r["byte_exact_goodput_mbps"] for r in subset]),
            mean_tx_sample_power=mean_ci([r["mean_tx_sample_power"] for r in subset]),
            targets=[dict(delay_samples=t["delay_samples"], **{field: mean_ci([
                r["targets"][i][field] for r in subset if r["targets"][i][field] is not None])
                for field in ("pd", "range_rmse_m", "output_snr_db")},
                miss_rate=mean_ci([1-r["targets"][i]["pd"] for r in subset])) for i,t in enumerate(TARGETS)])
    enough = len(pair_seeds) == len(args.seeds) and not invalid
    pfa_ok = len(detectors) == 2 and all(d["validation"]["pass_"] for d in detectors.values())
    report = dict(status="COMPLETE" if enough and pfa_ok else "PARTIAL", selection=selected,
        protocol=json.loads((args.output/"protocol.json").read_text()),
        valid_paired_seeds=pair_seeds, invalid_runs=invalid,
        detectors=detectors, groups=summaries, paired_D_minus_Q=comparisons,
        fixed_pfa_comparison_eligible=enough and pfa_ok, rows=rows,
        fair_plans=json.loads((args.output/"fair_plans.json").read_text()),
        plan_validation=json.loads((args.output/"plan_validation.json").read_text()),
        limitations=["software radios only; no physical N310 verification",
            "constellation choices and model prediction are in fair_plans, separately from measurements",
            "BER is an uncoded ideal-CSI AWGN model constraint, not a measured payload BER guarantee",
            "RF prediction models data and fixed pilots; unit-power packet headers and frame normalization cause model/measurement differences",
            "Pd is a threshold crossing in a +/-2-bin truth-centered gate; Pfa is per cell",
            "RMSE is conditional on detection and must be read with miss rate",
            "goodput is at fixed offered load, not link capacity",
            "paired noise seed and payloads do not guarantee sample-exact runtime alignment"])
    rf.write_json(args.output/"report.json", report)
    emit({k: report[k] for k in ("status", "valid_paired_seeds", "invalid_runs", "groups", "paired_D_minus_Q", "fixed_pfa_comparison_eligible")})
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("scout", "compare", "analyze"))
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scout-snrs", type=float, nargs="+", default=[-30, -25, -20])
    parser.add_argument("--seeds", type=int, nargs="+", default=list(range(501, 511)))
    parser.add_argument("--cpis", type=int, default=100)
    parser.add_argument("--dl-snr", type=float, default=15)
    args = parser.parse_args()
    if sys.platform != "linux" or args.cpis < 100 or len(args.seeds) < 2 or len(set(args.seeds)) != len(args.seeds):
        parser.error("requires Linux, >=100 CPI and >=2 unique seeds")
    families = [set(args.seeds), {s+10000 for s in args.seeds}, {s+20000 for s in args.seeds},
                {30000, 30001}, set(range(40000, 41000))]
    if any(a & b for i,a in enumerate(families) for b in families[i+1:]):
        parser.error("independent seed splits overlap")
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    protocol = dict(seeds=args.seeds, cpis_per_seed=args.cpis, symbols_per_cpi=100,
        sample_rate_hz=61440000, average_power=1, peak_power=4, digital_tx_rms=.05,
        sensing_symbol_stride=20, sensing_symbol_offset=SENSING_PHASE,
        min_rate_bits=2, communication_reference_snr_db=args.dl_snr,
        ber_model_threshold=BER, receiver="native-order Hamming window; sum(w^2 nu/p)",
        payload_power_guard=PAYLOAD_GUARD,
        sensing_snr_definition="measured QPSK TX power times -40 dB path divided by common sensing AWGN power",
        paired_run_order="Q,D for even seed index; D,Q for odd seed index", seed_offsets=dict(calibration=10000, validation=20000),
        mti=False, uplink=False, dynamic=False, false_alarm_probability_per_cell=.001,
        range_cells=[1,127], range_gate_bins=2,
        source_sha256={str(p.relative_to(ROOT)): rf.sha(p) for p in [Path(__file__),
            ROOT/"scripts/rehearse_hardware_faults.py", ROOT/"scripts/rf_sensing_experiment.py",
            ROOT/"scripts/rf_sensing_statistics.py", ROOT/"scripts/prepare_rf_sensing_run.py",
            ROOT/"src/power_control/SensingExperimentPlan.cpp",
            ROOT/"src/power_control/Phase2Optimizer.cpp", ROOT/"include/power_control/Phase2Optimizer.hpp"]})
    protocol_file = args.output/"protocol.json"
    if protocol_file.exists() and json.loads(protocol_file.read_text()) != protocol:
        raise ValueError("protocol changed; use a new output directory")
    rf.write_json(protocol_file, protocol)
    calibration_file = args.output/"tx_calibration.json"
    if not calibration_file.exists():
        if args.command == "analyze":
            raise ValueError("analysis requires existing calibration; no radios started")
        audit, _, directory = point(args, "tx_calibration", "Q", 30000, 30, 8,
                                   dict(tx_power=.0025), "empty")
        if not audit["valid"]:
            raise RuntimeError("TX calibration invalid")
        rf.calibrate_tx(argparse.Namespace(recording=directory/"recordings", output=calibration_file))
        calibration = json.loads(calibration_file.read_text())
        calibration["payload_power"] = payload_power(directory/"recordings")
        calibration["pilot_positions"] = yaml.safe_load((directory/"BS.yaml").read_text())["ofdm_frame"]["pilot_positions"]
        rf.write_json(calibration_file, calibration)
    calibration = json.loads(calibration_file.read_text())
    calibration["sha256"] = rf.sha(calibration_file)
    if abs(calibration["tx_power"]/.0025-1) > .01:
        raise ValueError("actual TX normalization mismatch")
    args.plans = make_plans(args, calibration)
    validation_path = args.output/"plan_validation.json"
    if not validation_path.exists():
        if args.command == "analyze":
            raise ValueError("analysis requires existing plan validation")
        checked = {}
        for group in ("Q", "D"):
            plan = args.plans[group]
            if set(plan["ids"]) != {1}:
                raise ValueError("actual TX amplitude validation currently requires QPSK-selected plans")
            audit, _, directory = point(args, "plan_check", group, 30001, 30, 8, calibration, "empty")
            actual = payload_power(directory/"recordings", plan["power"])
            if not audit["valid"] or actual["minimum"] < args.plans["payload_power_lower_bound"]:
                raise ValueError("actual payload normalization violates conservative BER model")
            checked[group] = dict(valid=True, normalized_payload_power=actual,
                minimum_model_margin_db=float(10*np.log10(np.min(np.asarray(plan["power"])/
                    np.asarray(plan["ber_minimum_power"])))), directory=str(directory))
        rf.write_json(validation_path, checked)
    if args.command == "scout":
        probes = []
        for i,snr in enumerate(args.scout_snrs):
            na, noise, _ = point(args, "scout_empty", "Q", 40000+i*2, snr, 100, calibration, "empty")
            pa, profiles, _ = point(args, "scout_target", "Q", 40001+i*2, snr, 100, calibration, "strong_weak")
            if not na["valid"] or not pa["valid"]:
                probes.append(dict(snr_db=snr, valid=False))
            else:
                detector = calibrate_detector(noise, CELLS, .001)
                probes.append(dict(snr_db=snr, valid=True, **metrics(profiles, noise, detector)))
            rf.write_json(args.output/"scout.json", probes)
            emit(dict(scout=probes[-1]))
        candidates = [p for p in probes if p["valid"] and .1 <= p["targets"][1]["pd"] <= .9]
        if not candidates:
            raise RuntimeError("no measured transition; inspect scout.json before extending scout SNRs")
        selected = min(candidates, key=lambda p: (abs(p["targets"][1]["pd"]-.5), p["snr_db"]))
        rf.write_json(args.output/"selection.json", dict(snr_db=selected["snr_db"],
            exploratory_weak_pd=selected["targets"][1]["pd"], rule="Q weak Pd closest to 0.5 among 0.1..0.9 probes; independent formal seeds"))
        return 0
    selected = json.loads((args.output/"selection.json").read_text())
    if args.command == "compare":
        for split,offset,scene in (("calibration",10000,"empty"), ("validation",20000,"empty"), ("evaluation",0,"strong_weak")):
            for i,seed in enumerate(args.seeds):
                for group in (("Q", "D") if i % 2 == 0 else ("D", "Q")):
                    point(args, split, group, seed+offset, selected["snr_db"], args.cpis, calibration, scene)
    report = analyze(args, selected)
    return 0 if report["status"] == "COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
