#!/usr/bin/env python3
"""Aggregate a full-ISAC SNR sweep and generate paper-Fig.4-style allocations."""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from offline import DatasetLoader, schema


COLORS = {
    "QPSK": "#1f4e9e",
    "8APSK": "#17becf",
    "16APSK": "#9bd7ea",
    "16QAM": "#2ca02c",
    "32APSK": "#d95f5f",
    "64QAM": "#f2b134",
    "256QAM": "#8e63b6",
    "A-64APSK": "#7f7f7f",
    "B-64APSK": "#bcbd22",
    "C-64APSK": "#17becf",
    "D-16APSK": "#393b79",
    "E-16APSK": "#637939",
    "F-16APSK": "#8c6d31",
    "B-64APSK-offset": "#843c39",
    "C-64APSK-offset": "#7b4173",
    "D-16APSK-offset": "#3182bd",
}


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _number(value: Any) -> float | None:
    if value is None:
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _metric(link: dict[str, Any], name: str) -> float | None:
    return _number(link.get(name))


def _sensing_metrics(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"processed_batches": 0, "failed_batches": 0, "truth_metrics": {}}
    return _read(path)


def _collect_row(raw: Path, result: Path) -> dict[str, Any]:
    run = _read(result / "run.json")
    if (result / "isac" / "point_validation.json").is_file():
        isac_validation = _read(result / "isac" / "point_validation.json")
        communication_validation = sensing_validation = isac_validation
        communication_root = sensing_root = result / "isac"
    else:
        communication_validation = _read(
            result / "communication" / "point_validation.json"
        )
        sensing_validation = _read(result / "sensing" / "point_validation.json")
        communication_root = result / "communication"
        sensing_root = result / "sensing"
    communication = _read(
        communication_root / "communication" / "communication_report.json"
    )
    safety = _read(communication_root / "safety" / "power_control_safety.json")
    bs_sensing = _sensing_metrics(
        sensing_root / "sensing" / "bs_sensing_report.json"
    )
    ue_sensing = _sensing_metrics(
        sensing_root / "sensing" / "ue_sensing_report.json"
    )
    downlink = communication["links"]["downlink"]
    uplink = communication["links"]["uplink"]
    bs_truth = bs_sensing.get("truth_metrics", {})
    ue_truth = ue_sensing.get("truth_metrics", {})
    rms = {item["role"]: item for item in safety.get("roles", [])}

    return {
        "channel_profile": run["channel_profile"],
        "snr_db": float(run["target_snr_db"]),
        "point": result.name,
        "capture_valid": bool(communication_validation["valid"] and sensing_validation["valid"]),
        "digital_output_compliant": bool(safety["compliant"]),
        "dynamic_plan_frames": int(communication_validation.get("dynamic_plan_frames", 0)),
        "bs_monostatic_operational": int(bs_sensing.get("processed_batches", 0)) > 0,
        "bs_monostatic_batches": int(bs_sensing.get("processed_batches", 0)),
        "bs_monostatic_pd": _number(bs_truth.get("detection_probability")),
        "bs_monostatic_range_rmse_m": _number(bs_truth.get("range_rmse_m")),
        "bs_monostatic_velocity_rmse_mps": _number(bs_truth.get("velocity_rmse_mps")),
        "ue_bistatic_operational": int(ue_sensing.get("processed_batches", 0)) > 0,
        "ue_bistatic_batches": int(ue_sensing.get("processed_batches", 0)),
        "ue_bistatic_pd": _number(ue_truth.get("detection_probability")),
        "ue_bistatic_range_rmse_m": _number(ue_truth.get("range_rmse_m")),
        "ue_bistatic_velocity_rmse_mps": _number(ue_truth.get("velocity_rmse_mps")),
        "downlink_operational": int(downlink.get("tx_frames", 0)) > 0 and int(downlink.get("rx_frames", 0)) > 0,
        "downlink_matched_frames": int(downlink.get("matched_frames", 0)),
        "downlink_coded_ber": _metric(downlink, "coded_ber"),
        "downlink_information_ber": _metric(downlink, "information_ber"),
        "downlink_bler": _metric(downlink, "bler"),
        "downlink_per": _metric(downlink, "per"),
        "downlink_ser": _metric(downlink, "ser"),
        "downlink_evm_db": _metric(downlink, "evm_db"),
        "uplink_operational": int(uplink.get("tx_frames", 0)) > 0 and int(uplink.get("rx_frames", 0)) > 0,
        "uplink_matched_frames": int(uplink.get("matched_frames", 0)),
        "uplink_coded_ber": _metric(uplink, "coded_ber"),
        "uplink_information_ber": _metric(uplink, "information_ber"),
        "uplink_bler": _metric(uplink, "bler"),
        "uplink_per": _metric(uplink, "per"),
        "uplink_ser": _metric(uplink, "ser"),
        "uplink_evm_db": _metric(uplink, "evm_db"),
        "bs_tx_rms": _number(rms.get(schema.ROLE_BS_DOWNLINK_TX, {}).get("rms")),
        "bs_tx_peak": _number(rms.get(schema.ROLE_BS_DOWNLINK_TX, {}).get("peak")),
        "bs_tx_papr_db": _number(rms.get(schema.ROLE_BS_DOWNLINK_TX, {}).get("papr_db")),
        "ue_tx_rms_active": _number(rms.get(schema.ROLE_UE_UPLINK_TX, {}).get("rms")),
        "ue_tx_peak_active": _number(rms.get(schema.ROLE_UE_UPLINK_TX, {}).get("peak")),
        "ue_tx_papr_db_active": _number(rms.get(schema.ROLE_UE_UPLINK_TX, {}).get("papr_db")),
        "raw_capture": str(raw),
        "result_dir": str(result),
    }


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _plot_snr(rows: list[dict[str, Any]], output: Path) -> None:
    profiles = sorted({str(row["channel_profile"]) for row in rows})
    fig, axes = plt.subplots(2, 2, figsize=(13, 8), constrained_layout=True)
    specifications = [
        ("bs_monostatic_range_rmse_m", "BS monostatic sensing", "Range RMSE (m)", False),
        ("ue_bistatic_range_rmse_m", "UE bistatic sensing", "Range RMSE (m)", False),
        ("downlink_coded_ber", "UE downlink communication", "Coded BER", True),
        ("uplink_coded_ber", "BS uplink communication", "Coded BER", True),
    ]
    for axis, (field, title, ylabel, logarithmic) in zip(axes.flat, specifications):
        for profile in profiles:
            selected = sorted(
                (row for row in rows if row["channel_profile"] == profile),
                key=lambda row: row["snr_db"],
            )
            x = [row["snr_db"] for row in selected]
            y = [np.nan if row[field] is None else max(float(row[field]), 1.0e-8) for row in selected]
            axis.plot(x, y, marker="o", label=profile)
        if logarithmic:
            axis.set_yscale("log")
        axis.set_title(title)
        axis.set_xlabel("Target SNR (dB)")
        axis.set_ylabel(ylabel)
        axis.grid(True, which="both", alpha=0.3)
    axes[0, 0].legend(fontsize=8)
    fig.suptitle("Power Control full-ISAC performance across channel profiles")
    fig.savefig(output / "four_direction_performance_vs_snr.png", dpi=180)
    plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(12, 4), constrained_layout=True)
    for axis, field, title in (
        (axes[0], "bs_monostatic_pd", "BS monostatic detection probability"),
        (axes[1], "ue_bistatic_pd", "UE bistatic detection probability"),
    ):
        for profile in profiles:
            selected = sorted(
                (row for row in rows if row["channel_profile"] == profile),
                key=lambda row: row["snr_db"],
            )
            axis.plot(
                [row["snr_db"] for row in selected],
                [np.nan if row[field] is None else row[field] for row in selected],
                marker="o",
                label=profile,
            )
        axis.set(title=title, xlabel="Target SNR (dB)", ylabel="Probability", ylim=(-0.05, 1.05))
        axis.grid(True, alpha=0.3)
    axes[0].legend(fontsize=8)
    fig.savefig(output / "sensing_detection_probability_vs_snr.png", dpi=180)
    plt.close(fig)


def _plot_safety(rows: list[dict[str, Any]], output: Path) -> None:
    labels = [str(row["point"]) for row in rows]
    x = np.arange(len(rows))
    fig, axes = plt.subplots(2, 1, figsize=(14, 7), sharex=True, constrained_layout=True)
    axes[0].plot(x, [row["bs_tx_rms"] for row in rows], "o-", label="BS DL RMS")
    axes[0].plot(x, [row["ue_tx_rms_active"] for row in rows], "o-", label="UE UL active RMS")
    axes[0].axhline(0.35, color="red", linestyle="--", label="RMS limit")
    axes[0].set_ylabel("Normalized RMS")
    axes[0].legend()
    axes[1].plot(x, [row["bs_tx_peak"] for row in rows], "o-", label="BS DL peak")
    axes[1].plot(x, [row["ue_tx_peak_active"] for row in rows], "o-", label="UE UL active peak")
    axes[1].axhline(1.0, color="red", linestyle="--", label="Peak limit")
    axes[1].set_ylabel("Normalized peak")
    axes[1].legend()
    axes[1].set_xticks(x, labels, rotation=45, ha="right", fontsize=8)
    axes[0].grid(True, alpha=0.3)
    axes[1].grid(True, alpha=0.3)
    fig.savefig(output / "digital_output_safety.png", dpi=180)
    plt.close(fig)


def _allocation_data(raw_point: Path) -> tuple[dict[str, Any], np.ndarray]:
    loaders = [DatasetLoader(path.parent) for path in sorted(raw_point.rglob("dataset.json"))]
    plan = None
    channel_estimates: list[np.ndarray] = []
    for loader in loaders:
        for frame in loader.list_frames(role=schema.ROLE_BS_DOWNLINK_TX):
            if frame.metadata.get("power_control"):
                plan = frame.metadata["power_control"]
        for frame in loader.list_frames(role=schema.ROLE_BS_UPLINK_RX):
            values = frame.load_npy("channel_est", mmap_mode=None, required=False)
            if values is not None:
                current = np.asarray(values)
                if current.ndim > 1:
                    current = current[-1]
                channel_estimates.append(current.reshape(-1))
    if plan is None:
        raise RuntimeError(f"no activated dynamic plan in {raw_point}")
    if not channel_estimates:
        raise RuntimeError(f"no BS uplink CSI in {raw_point}")
    gain = np.mean(np.abs(np.stack(channel_estimates)) ** 2, axis=0)
    gain /= max(float(np.mean(gain)), 1.0e-15)
    return plan, gain


def _plot_allocation(raw_point: Path, output: Path, profile: str) -> dict[str, Any]:
    plan, gain = _allocation_data(raw_point)
    names = np.asarray(plan["constellation_names"], dtype=object)
    powers = np.asarray(plan["power_linear"], dtype=float)
    if not (gain.size == names.size == powers.size):
        raise RuntimeError(f"allocation/CSI size mismatch in {raw_point}")
    order = np.argsort(gain)[::-1]
    csv_path = output / f"fig4_allocation_{profile}.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["sorted_rank", "native_subcarrier", "channel_gain_normalized", "constellation", "power_linear"])
        for rank, subcarrier in enumerate(order):
            writer.writerow([rank, int(subcarrier), float(gain[subcarrier]), names[subcarrier], float(powers[subcarrier])])

    fig, axis = plt.subplots(figsize=(14, 5), constrained_layout=True)
    x = np.arange(order.size)
    sorted_names = names[order]
    sorted_powers = powers[order]
    for name in COLORS:
        mask = sorted_names == name
        if np.any(mask):
            axis.bar(x[mask], sorted_powers[mask], width=1.0, color=COLORS[name], label=name, linewidth=0)
    axis.set(xlabel="Subcarrier rank (sorted by channel gain)", ylabel="Allocated power $P_n$", title=f"{profile}: Phase4 allocation (paper Fig. 4 style)")
    axis.grid(True, axis="y", alpha=0.25)
    second = axis.twinx()
    second.plot(x, gain[order], color="red", linewidth=0.8, label="$|H_n|^2$ (normalized)")
    second.set_ylabel("Normalized channel gain $|H_n|^2$", color="red")
    handles, labels = axis.get_legend_handles_labels()
    h2, l2 = second.get_legend_handles_labels()
    axis.legend(handles + h2, labels + l2, ncol=4, fontsize=8, loc="upper right")
    image = output / f"fig4_allocation_{profile}.png"
    fig.savefig(image, dpi=180)
    plt.close(fig)
    return {
        "channel_profile": profile,
        "source": str(raw_point),
        "plan_id": int(plan["plan_id"]),
        "activation_frame": int(plan["activation_frame"]),
        "constellation_counts": dict(Counter(str(value) for value in names)),
        "average_power": float(np.mean(powers)),
        "peak_power": float(np.max(powers)),
        "figure": str(image),
        "subcarrier_csv": str(csv_path),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw_root", type=Path)
    parser.add_argument("--point-results", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    rows = []
    for result in sorted(path for path in args.point_results.iterdir() if path.is_dir()):
        rows.append(_collect_row(args.raw_root / result.name, result))
    rows.sort(key=lambda row: (str(row["channel_profile"]), float(row["snr_db"])))
    if not rows:
        raise RuntimeError("no point results found")
    _write_csv(args.output / "four_direction_snr_sweep.csv", rows)
    (args.output / "four_direction_snr_sweep.json").write_text(
        json.dumps(rows, indent=2) + "\n", encoding="utf-8"
    )
    _plot_snr(rows, args.output)
    _plot_safety(rows, args.output)

    allocations = []
    allocation_errors = []
    for profile in sorted({str(row["channel_profile"]) for row in rows}):
        candidates = sorted(
            (row for row in rows if row["channel_profile"] == profile and row["dynamic_plan_frames"] > 0),
            key=lambda row: float(row["snr_db"]),
            reverse=True,
        )
        if not candidates:
            allocation_errors.append(f"{profile}: no activated dynamic plan")
            continue
        try:
            allocations.append(
                _plot_allocation(
                    args.raw_root
                    / str(candidates[0]["point"])
                    / (
                        "isac"
                        if (
                            args.raw_root
                            / str(candidates[0]["point"])
                            / "isac"
                        ).is_dir()
                        else "communication"
                    ),
                    args.output,
                    profile,
                )
            )
        except Exception as error:
            allocation_errors.append(f"{profile}: {error}")

    direction_fields = (
        "bs_monostatic_operational",
        "ue_bistatic_operational",
        "downlink_operational",
        "uplink_operational",
    )
    health = {
        "all_points_capture_valid": all(row["capture_valid"] for row in rows),
        "all_points_digital_output_compliant": all(row["digital_output_compliant"] for row in rows),
        "all_four_directions_operational": all(all(row[field] for field in direction_fields) for row in rows),
        "direction_operational_counts": {
            field: sum(bool(row[field]) for row in rows) for field in direction_fields
        },
        "total_points": len(rows),
        "allocation_figures": allocations,
        "allocation_errors": allocation_errors,
        "hardware_boundary": (
            "Normalized digital RMS/peak/PAPR checks do not certify N310 connector power; "
            "use rated attenuation/isolation and measure RF power before hardware connection."
        ),
    }
    health["normal"] = bool(
        health["all_points_capture_valid"]
        and health["all_points_digital_output_compliant"]
        and health["all_four_directions_operational"]
        and not allocation_errors
    )
    (args.output / "four_direction_health.json").write_text(
        json.dumps(health, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"Full-ISAC sweep summary: points={len(rows)} normal={health['normal']} "
        f"allocations={len(allocations)}"
    )
    return 0 if health["normal"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
