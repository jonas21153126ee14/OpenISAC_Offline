#!/usr/bin/env python3
"""Create a NEW, frozen BS/UE run folder; never start a radio or edit a base YAML.

This is a narrow handbook configuration checker, not hardware qualification or
the legacy preflight_recording.py (whose N310 baseline is fixed at 30.72 MS/s).
Requires PyYAML. Compares a pure-QPSK uniform baseline Q against frozen optimized
D (Rmin=2, recomputed using the shared synthetic CSI on 2026-10-01).
"""
import argparse
import copy
import hashlib
import json
import math
from pathlib import Path
import re
import shutil

import yaml

BUNDLE = Path(__file__).resolve().parent / "experiments" / "rf_sensing"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_yaml(path):
    result = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    if not isinstance(result, dict):
        raise ValueError(f"not a YAML mapping: {path}")
    return result


def check_pair(bs, ue, group, rate):
    """Fail on the acquisition contracts this preparation tool controls."""
    if group not in {"Q", "D"}:
        raise ValueError("this protocol compares only Q and D")
    if rate != 2:
        raise ValueError("this protocol requires the same minimum rate of 2")
    errors = []
    for section, keys in {
        "rf_sampling": ["sample_rate", "bandwidth"],
        "downlink": ["center_freq"],
        "ofdm_frame": ["fft_size", "cp_length", "num_symbols", "sensing_symbol_num",
                       "sync_pos", "zc_root", "pilot_positions", "midframe_pilot_symbols",
                       "midframe_pilot_seed", "enable_sec_sync_symbol",
                       "enable_cfo_training_sequence", "cfo_training_period_samples"],
        "power_control": ["constellations", "power_linear", "plan_id", "experiment_tx_rms",
                          "minimum_average_rate", "optimizer_minimum_average_rate"],
    }.items():
        for key in keys:
            if bs.get(section, {}).get(key) != ue.get(section, {}).get(key):
                errors.append(f"BS/UE mismatch: {section}.{key}")
    for role, cfg in [("BS", bs), ("UE", ue)]:
        rf, ofdm, pc, sensing = (cfg[x] for x in ["rf_sampling", "ofdm_frame", "power_control", "sensing"])
        if rf["sample_rate"] not in [30720000, 61440000] or rf["bandwidth"] != rf["sample_rate"]:
            errors.append(f"{role}: handbook supports only matched 30.72/61.44 rates")
        if (ofdm["fft_size"], ofdm["cp_length"], ofdm["num_symbols"], ofdm["sensing_symbol_num"]) != (1024, 128, 100, 100):
            errors.append(f"{role}: unsupported OFDM frame layout")
        if cfg["radio"]["radio_backend"] != "uhd" or cfg["uplink"]["enabled"]:
            errors.append(f"{role}: must be UHD, downlink-only")
        if not pc["enabled"] or pc["dynamic_enabled"] or pc["optimizer_enabled"] or pc["dynamic_announcement_only"]:
            errors.append(f"{role}: fixed allocation mode not active")
        if pc["minimum_average_rate"] != 2 or pc["optimizer_minimum_average_rate"] != 2:
            errors.append(f"{role}: both plan and optimizer minimum rates must be 2")
        if pc["optimizer_power_policy"] != ("uniform" if group == "Q" else "optimized"):
            errors.append(f"{role}: incorrect power policy")
        if len(pc["constellations"]) != 1024 or len(pc["power_linear"]) != 1024:
            errors.append(f"{role}: expected 1024 allocation entries")
        powers = pc["power_linear"]
        if any(not math.isfinite(x) or x <= 0 or x > 4 + 1e-8 for x in powers):
            errors.append(f"{role}: invalid power values")
        if abs(sum(powers)/len(powers)-1) > 1e-8:
            errors.append(f"{role}: average allocation power is not 1")
        if group == "Q" and any(abs(x-1) > 1e-8 for x in powers):
            errors.append(f"{role}: uniform allocation changed")
        if group == "Q" and (set(pc["constellations"]) != {"QPSK"}
                             or pc["minimum_average_rate"] != 2):
            errors.append(f"{role}: Q must remain pure QPSK at 2 bits/subcarrier")
        offset, stride = sensing["symbol_offset"], sensing["symbol_stride"]
        forbidden = set(ofdm.get("midframe_pilot_symbols", [])) | {ofdm["sync_pos"]}
        if ofdm.get("enable_sec_sync_symbol"):
            forbidden.add(0)
        if ofdm.get("enable_cfo_training_sequence"):
            forbidden.add(ofdm["sync_pos"] + 1)
        if set(range(offset, 100, stride)) & forbidden:
            errors.append(f"{role}: selected sensing symbols include sync/training/pilots")
        if sensing["mti_enabled"] or sensing["output_mode"] != "dense":
            errors.append(f"{role}: expected dense pre-MTI measurement")
        args = cfg["usrp_device"].get("device_args", "")
        fields = dict(x.strip().split("=", 1) for x in args.split(",") if "=" in x)
        if fields.get("type") != "n3xx" or not (fields.get("addr") or fields.get("serial")):
            errors.append(f"{role}: missing explicit N3xx address or serial")
        if float(fields.get("master_clock_rate", 0)) != 122880000:
            errors.append(f"{role}: expected master_clock_rate=122.88e6")
        clock = cfg.get("clock_time", cfg["usrp_device"])
        if (clock.get("clock_source"), clock.get("time_source")) not in [
            ("internal", "internal"), ("external", "external"), ("gpsdo", "gpsdo")]:
            errors.append(f"{role}: explicitly qualify the clock/time-source pair first")
        rec = cfg["offline_recorder"]
        if not rec["enable"] or not rec["max_frames"] or rec["frame_stride"] != 1:
            errors.append(f"{role}: incomplete recording configuration")
    if bs["downlink"]["tx_channel"] != 0 or bs["sensing"]["rx_channels"][0]["usrp_channel"] != 0:
        errors.append("BS: this handbook assumes RF0 TX and RF0 RX2")
    if bs["sensing"]["rx_channels"][0]["rx_antenna"] != "RX2" or ue["sensing"]["bi_enabled"]:
        errors.append("incorrect sensing topology")
    if ue["downlink"].get("rx_channel") not in range(4):
        errors.append("UE: rx_channel must be 0..3")
    if errors:
        raise ValueError("\n".join(errors))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bs-base", type=Path, required=True)
    p.add_argument("--ue-base", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--run-id", required=True)
    p.add_argument("--group", choices=["Q", "D"], required=True)
    p.add_argument("--rate", type=int, choices=[2], default=2,
                   help="common minimum rate: 2 bits/subcarrier; old D4/D6 are excluded")
    p.add_argument("--sample-rate", type=int, choices=[30720000, 61440000], default=61440000)
    p.add_argument("--tx-gain", type=float, required=True)
    p.add_argument("--bs-rx-gain", type=float, required=True)
    p.add_argument("--ue-rx-gain", type=float, required=True)
    p.add_argument("--alignment", type=int, required=True)
    p.add_argument("--cpis", type=int, default=100)
    p.add_argument("--stage", choices=["bringup", "scout", "calibration", "validation", "evaluation", "motion"], default="bringup")
    p.add_argument("--distance-m", type=float)
    p.add_argument("--diagnostic-iq", action="store_true")
    a = p.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", a.run_id):
        p.error("run-id must be 1..100 ASCII letters, digits, '_' or '-'")
    if a.output.exists():
        p.error("output already exists; use a new run folder")
    if a.cpis < 1 or a.cpis > 10000:
        p.error("cpis must be 1..10000")
    if not all(math.isfinite(x) for x in [a.tx_gain, a.bs_rx_gain, a.ue_rx_gain]):
        p.error("gains must be finite")
    if a.distance_m is not None and (not math.isfinite(a.distance_m) or a.distance_m <= 0):
        p.error("distance must be positive and finite")
    if a.stage in ["scout", "evaluation"] and a.distance_m is None:
        p.error("target-present scout/evaluation requires measured --distance-m")
    manifest = json.loads((BUNDLE/"catalog_and_provenance.json").read_text(encoding="utf-8"))
    names = {row["id"]: row["name"] for row in manifest["catalog"]}
    plan_path = BUNDLE/f"{a.group}_r{a.rate}.json"
    if a.group == "Q":
        plan = dict(ids=[1]*1024, power=[1.]*1024, minimum_rate=2, achieved_rate=2)
    else:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        expected_hash = manifest["plan_sha256"][plan_path.name]
        if sha(plan_path) != expected_hash:
            raise ValueError("frozen plan hash mismatch")
        allowed = set(range(1, 17))
        achieved = sum(next(row["bits"] for row in manifest["catalog"] if row["id"] == x)
                       for x in plan["ids"])/len(plan["ids"])
        if (not set(plan["ids"]) <= allowed or plan["minimum_rate"] != a.rate
                or not math.isfinite(plan["achieved_rate"])
                or abs(achieved-plan["achieved_rate"]) > 1e-8 or achieved < a.rate-1e-8):
            raise ValueError("plan constellation/rate constraints failed")
    base = {"BS": load_yaml(a.bs_base), "UE": load_yaml(a.ue_base)}
    configs = copy.deepcopy(base)
    for role, cfg in configs.items():
        cfg["radio"] = dict(radio_backend="uhd")
        cfg.pop("simulation", None)
        cfg["rf_sampling"].update(sample_rate=a.sample_rate, bandwidth=a.sample_rate, rx_agc_enable=False)
        cfg["ofdm_frame"].update(fft_size=1024, cp_length=128, num_symbols=100, sensing_symbol_num=100)
        cfg["cpu_cores"].update(affinity_mode="auto", reserved_physical_cores=2)
        cfg["uplink"].update(enabled=False, symbol_count=0, guard_symbols=0, arq_enabled=False, ertm_to_enable=False)
        cfg["downlink"]["arq_enabled"] = False
        pc = cfg["power_control"]
        for key in ["subcarrier_groups", "allocations", "constellations", "power_linear"]:
            pc.pop(key, None)
        pc.update(enabled=True, optimizer_enabled=False, dynamic_enabled=False,
                  dynamic_announcement_only=False, optimizer_monostatic_only=False,
                  optimizer_standalone_monostatic=False,
                  optimizer_minimum_average_rate=2., optimizer_average_power=1.,
                  optimizer_peak_power=4., optimizer_coherent_symbols=100,
                  optimizer_allowed_constellations=[names[i] for i in ([1] if a.group=="Q" else range(1,17))],
                  optimizer_power_policy="uniform" if a.group=="Q" else "optimized",
                  constellations=[names[x] for x in plan["ids"]], power_linear=plan["power"],
                  average_power=1., peak_power=4., minimum_average_rate=plan["minimum_rate"],
                  coherent_symbols=100, sensing_mode="RF", experiment_tx_rms=.05,
                  plan_id=12000+ord(a.group)*10+int(plan["minimum_rate"]))
        sensing = cfg["sensing"]
        sensing.update(backend_processing_enabled=False, mti_enabled=False, output_mode="dense",
                       symbol_stride=20, symbol_offset=3, range_fft_size=1024, doppler_fft_size=100)
        if role == "BS":
            cfg["downlink"]["tx_gain"] = a.tx_gain
            cfg["downlink"]["tx_channel"] = 0
            sensing["rx_channel_count"] = 1
            sensing["rx_channels"] = sensing["rx_channels"][:1]
            sensing["rx_channels"][0].update(usrp_channel=0, rx_antenna="RX2", rx_gain=a.bs_rx_gain,
                                            alignment=a.alignment, enable_system_delay_estimation=False)
        else:
            cfg["rf_sampling"]["rx_gain"] = a.ue_rx_gain
            sensing["bi_enabled"] = False
        net = cfg["network_output"]
        net.update(udp_input_ip="127.0.0.1", udp_output_ip="127.0.0.1",
                   udp_input_port=50000 if role=="BS" else 50002,
                   udp_output_port=50003 if role=="BS" else 50001,
                   mono_sensing_output_enabled=False, bi_sensing_output_enabled=False)
        cfg.setdefault("runtime", {})["default_out_ip"] = "127.0.0.1"
        cfg.setdefault("logging", {}).setdefault("modules", {}).update(config="info", radio="info", sync="info", mod_profiling="info")
        cfg["offline_recorder"] = dict(enable=True, output_dir="./recordings", dataset_id=a.run_id+"_"+role.lower(),
            node_id=role.lower()+"0", profile="isac_full" if role=="BS" else "communication_full",
            queue_capacity_frames=256, start_trigger="first_payload", start_frame=0, max_frames=a.cpis,
            frame_stride=1, drop_policy="drop_newest", save_raw_iq=a.diagnostic_iq,
            save_grid=False, save_bits=False, save_llr=False, save_rd=False, save_channel=role=="BS",
            capture_pre_sync_raw_iq=False, yaml_snapshots=["BS.yaml", "UE.yaml"])
    check_pair(configs["BS"], configs["UE"], a.group, a.rate)
    a.output.mkdir(parents=True, exist_ok=False)
    for role, cfg in configs.items():
        (a.output/f"{role}.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
    record = dict(schema_version=3, comparison_protocol="pure_QPSK_uniform_vs_frozen_D_rmin2",
        baseline_rate_bits=2, optimized_minimum_rate_bits=a.rate,
        achieved_rate_bits=plan["achieved_rate"], common_minimum_rate_bits=2,
        run_id=a.run_id, stage=a.stage, group=a.group,
        minimum_rate=plan["minimum_rate"], expected_cpis=a.cpis, distance_m=a.distance_m,
        sample_rate_hz=a.sample_rate, nominal_bandwidth_hz=a.sample_rate, alignment_samples=a.alignment,
        alignment_status="must_be_calibrated_on_site", tx_gain_db=a.tx_gain, bs_rx_gain_db=a.bs_rx_gain,
        ue_rx_gain_db=a.ue_rx_gain, digital_tx_rms=.05, antenna_power_watts=None,
        configuration_checks="PASS - static YAML contracts only", hardware_validation="NOT_RUN",
        sensing_statistics="NOT_COMPUTED", disk_free_at_prepare_bytes=shutil.disk_usage(a.output).free,
        plan_origin="pure QPSK uniform traditional waveform baseline" if a.group=="Q" else manifest["origin"],
        plan_sha256=None if a.group=="Q" else sha(plan_path), preparer_sha256=sha(__file__),
        base_sha256={"BS":sha(a.bs_base),"UE":sha(a.ue_base)},
        yaml_sha256={role:sha(a.output/f"{role}.yaml") for role in configs},
        scene_notes=None, chair_position=None, reflector_height_m=None, reflector_orientation=None,
        operator_clear_of_beam=None, actual_rate_readback_hz=None, actual_bandwidth_readback_hz=None,
        actual_center_frequency_hz=None, generation=None, binary_sha256=None,
        digital_power_check=None, valid_cpis=None, block_id=None, trial_status="PENDING", failure_reason=None)
    (a.output/"run_sheet.json").write_text(json.dumps(record, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(json.dumps({"output":str(a.output.resolve()), "configuration_checks":"PASS", "hardware":"NOT_RUN",
        "note":"Copy BOTH YAML files to BOTH hosts; launch each binary from this new run directory."}, ensure_ascii=False))


if __name__ == "__main__":
    main()
