#!/usr/bin/env python3
"""Compare analytic and joint-CSI active plans on one monostatic CSI vector."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np


def _load_active_plan(dataset: Path) -> tuple[dict, Path]:
    frames = sorted(dataset.glob("nodes/*/roles/bs_downlink_tx/frames/*/metadata.json"))
    for metadata_path in frames:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if isinstance(metadata.get("power_control"), dict):
            return metadata, metadata_path.parent
    raise RuntimeError(f"{dataset} has no recorded active BS downlink plan")


def _plan_summary(metadata: dict, sensing_csi: np.ndarray) -> dict[str, float | int | bool]:
    plan = metadata["power_control"]
    power = np.asarray(plan["power_linear"], dtype=np.float64)
    bits = np.asarray(plan["bits_per_symbol"], dtype=np.float64)
    constraints = plan["constraints"]
    if power.shape != sensing_csi.shape:
        raise RuntimeError("plan and sensing CSI lengths differ")
    log_gain = np.log10(np.maximum(sensing_csi, np.finfo(np.float64).tiny))
    correlation = float(np.corrcoef(log_gain, power)[0, 1])
    order = np.argsort(sensing_csi)
    quartile = max(1, sensing_csi.size // 4)
    return {
        "plan_id": int(plan["plan_id"]),
        "achieved_average_rate": float(bits.mean()),
        "mean_power": float(power.mean()),
        "maximum_power": float(power.max()),
        "weighted_received_sensing_energy": float(np.dot(sensing_csi, power)),
        "log_sensing_gain_power_correlation": correlation,
        "strongest_quartile_mean_power": float(power[order[-quartile:]].mean()),
        "weakest_quartile_mean_power": float(power[order[:quartile]].mean()),
        "average_power_constraint_pass": bool(
            abs(power.mean() - float(constraints["average_power"])) <= 1.0e-7
        ),
        "peak_power_constraint_pass": bool(
            power.max() <= float(constraints["peak_power"]) + 1.0e-7
        ),
        "minimum_rate_constraint_pass": bool(
            bits.mean() + 1.0e-9 >= float(constraints["minimum_average_rate"])
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("analytic_bs_dataset", type=Path)
    parser.add_argument("joint_bs_dataset", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    analytic, _ = _load_active_plan(args.analytic_bs_dataset.resolve())
    joint, joint_frame = _load_active_plan(args.joint_bs_dataset.resolve())
    artifact = joint.get("artifacts", {}).get("power_control_monostatic_csi")
    if not isinstance(artifact, dict):
        raise RuntimeError("joint plan frame has no monostatic CSI artifact")
    sensing_csi = np.load(joint_frame / artifact["path"]).astype(np.float64)
    analytic_summary = _plan_summary(analytic, sensing_csi)
    joint_summary = _plan_summary(joint, sensing_csi)
    ratio = (
        joint_summary["weighted_received_sensing_energy"] /
        analytic_summary["weighted_received_sensing_energy"]
    )
    report = {
        "comparison_csi": "joint candidate monostatic CSI, native subcarrier order",
        "analytic": analytic_summary,
        "joint": joint_summary,
        "weighted_received_sensing_energy_gain_linear": ratio,
        "weighted_received_sensing_energy_gain_db": 10.0 * math.log10(ratio),
    }
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
