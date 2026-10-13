"""Derive experiment modes from the maintained N310 dynamic templates.

These helpers prepare dictionaries only; they never start a radio. Keeping
mode overrides here avoids separate, drifting copies of hardware YAML files.
"""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def hardware_config(role, mode="joint", *, root=ROOT):
    if role not in ("BS", "UE") or mode not in ("baseline", "announcement", "joint"):
        raise ValueError("unknown hardware role or experiment mode")
    path = Path(root) / "config" / f"{role}_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    pc = cfg["power_control"]
    if mode == "baseline":
        cfg["power_control"] = dict(enabled=False, optimizer_enabled=False, dynamic_enabled=False)
    elif mode == "announcement":
        pc.update(dynamic_announcement_only=True, dynamic_minimum_announcements=3,
                  dynamic_announcement_guard_frames=256)
        if role == "BS":
            pc.update(optimizer_monostatic_only=True, optimizer_sensing_csi_source="monostatic")
        else:
            pc["optimizer_enabled"] = False
            cfg["sensing"]["bi_enabled"] = False
        cfg["uplink"]["enabled"] = False
    elif mode == "joint":
        # The maintained templates are DL-only; joint mode must opt into UL/ACK.
        pc.update(dynamic_announcement_only=False, optimizer_monostatic_only=False,
                  optimizer_standalone_monostatic=False)
        cfg["uplink"].update(enabled=True, symbol_start=90, symbol_count=10, guard_symbols=1)
    return cfg


def rf_spec(preset="standard"):
    """Independent mutable specification for the optional four-group simulator."""
    if preset not in ("standard", "transition"):
        raise ValueError("unknown RF simulation preset")
    spec = dict(schema_version=1, receiver="RF", sample_rate_hz=30720000,
                fft_size=1024, cp_length=128, coherent_symbols=100, symbol_stride=20,
                average_power=1.0, peak_power=4.0, minimum_rates=[4, 6],
                reference_snr_db=list(range(0, 31, 5)), seeds=list(range(10)),
                cpis_per_seed=100, false_alarm_probability_per_cell=.001,
                calibration_seed_offset=10000, validation_seed_offset=20000,
                range_gate_bins=2, range_cells=[1, 127])
    scope = 16 if preset == "transition" else 13
    spec["groups"] = {g: dict(constellation_ids=list(range(1, 8 if g in "AB" else scope+1)),
                              power_policy="uniform" if g in "AC" else "optimized")
                      for g in "ABCD"}
    spec["scenes"] = dict(empty=[], single=[dict(delay_samples=8, relative_power_db=0, velocity_mps=0)],
                          strong_weak=[dict(delay_samples=8, relative_power_db=0, velocity_mps=0),
                                       dict(delay_samples=20, relative_power_db=-20, velocity_mps=0)])
    if preset == "transition":
        spec.update(communication_reference_snr_db=30, symbol_offset=3,
                    require_payload_sensing_symbols=True, recording_max_frames=100,
                    exploration_seed_offset=40000, extended_catalog_size=16,
                    reference_snr_db=[-40,-35,-30,-27.5,-25,-22.5,-20,-17.5,-15,-12.5,-10,-7.5,-5,0,5,10,20,30])
    return spec
