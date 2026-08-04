#!/usr/bin/env python3
"""Analyze every sensing batch available in one OpenISAC experiment."""

from __future__ import annotations

import argparse
import csv
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT_DIR = Path(__file__).resolve().parent
for candidate in (_REPOSITORY_ROOT, _SCRIPT_DIR):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import numpy as np

from offline import DatasetLoader, OpenISACMTIFilter, RadarProcessingConfig, range_doppler_from_channel, schema
from offline_analysis_common import (
    artifact_coverage,
    choose_directory,
    default_output_dir,
    discover_dataset_roots,
    issue_rows,
    read_json_if_present,
    write_json,
)
from sensing_targets import OsCfarParams, run_os_cfar_2d


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "選擇一次實驗的父資料夾或單一 Dataset，重算所有 sensing batch 的 RD，"
            "輸出解析度、峰值、OS-CFAR detections、runtime/offline 一致性與 RD 圖。"
        )
    )
    parser.add_argument("recording", nargs="?", type=Path)
    parser.add_argument("--output", type=Path, help="分析輸出資料夾")
    parser.add_argument("--no-plots", action="store_true", help="略過 RD PNG")
    parser.add_argument("--max-plots", type=int, default=20, help="最多輸出的 RD PNG 數")
    parser.add_argument("--cfar-alpha-db", type=float, default=16.99)
    parser.add_argument("--cfar-min-power-db", type=float, default=-80.0)
    parser.add_argument("--cfar-max-targets", type=int, default=64)
    return parser.parse_args(argv)


def _is_sensing_role(role: str) -> bool:
    return role == schema.ROLE_UE_BISTATIC or schema.is_monostatic_role(role)


def _load(selected: Path) -> list[dict[str, Any]]:
    datasets: list[dict[str, Any]] = []
    for root in discover_dataset_roots(selected):
        loader = DatasetLoader(root, validate=False)
        roles = [role for role in loader.list_roles() if _is_sensing_role(role)]
        frames = [frame for role in roles for frame in loader.list_frames(role=role)]
        if not frames:
            continue
        datasets.append(
            {
                "root": str(root),
                "dataset_id": loader.manifest.get("dataset_id"),
                "status": loader.manifest.get("status"),
                "profile": loader.manifest.get("profile"),
                "start_trigger": loader.manifest.get("start_trigger"),
                "nodes": loader.list_nodes(),
                "roles": {role: len(loader.list_frames(role=role)) for role in roles},
                "frame_count": len(frames),
                "artifact_coverage": artifact_coverage(frames),
                "validation_issues": issue_rows(loader.validate()),
                "gaps": loader.list_gaps(),
                "recorder_stats": read_json_if_present(root / "recorder_stats.json"),
                "loader": loader,
            }
        )
    if not datasets:
        raise RuntimeError("選取範圍內沒有 sensing role 的 committed frame")
    return datasets


def _radar_config(frame: Any) -> RadarProcessingConfig:
    ofdm = frame.metadata.get("ofdm", {})
    rf = frame.metadata.get("rf", {})
    sensing = frame.metadata.get("sensing", {})
    mode = str(sensing.get("mode", "monostatic"))
    return RadarProcessingConfig(
        sample_rate_hz=float(ofdm["sample_rate_hz"]),
        carrier_frequency_hz=float(rf["center_frequency_hz"]),
        fft_size=int(ofdm["fft_size"]),
        cp_length=int(ofdm["cp_length"]),
        symbol_stride=max(1, int(sensing.get("symbol_stride", 1))),
        range_fft_size=max(int(ofdm["fft_size"]), int(sensing.get("range_fft_size", ofdm["fft_size"]))),
        doppler_fft_size=max(
            int(sensing.get("symbol_count", 1)),
            int(sensing.get("doppler_fft_size", sensing.get("symbol_count", 1))),
        ),
        monostatic=mode == "monostatic",
        enable_mti=bool(sensing.get("mti_enabled", False)),
        range_window=str(sensing.get("range_window", "")) != "none",
        doppler_window=str(sensing.get("doppler_window", "")) != "none",
        doppler_fftshift=False,
        amplitude_normalization="openisac_backend",
    )


def _cfar_params(rows: int, cols: int, args: argparse.Namespace) -> OsCfarParams:
    train_d = max(2, min(12, max(2, rows // 12)))
    train_r = max(2, min(8, max(2, cols // 128)))
    guard_d = max(1, min(4, train_d // 3))
    guard_r = max(1, min(2, train_r // 3))
    return OsCfarParams(
        train_doppler=train_d,
        train_range=train_r,
        guard_doppler=guard_d,
        guard_range=guard_r,
        alpha_db=float(args.cfar_alpha_db),
        min_range_bin=1,
        dc_exclusion_bins=1,
        min_power_db=float(args.cfar_min_power_db),
        max_points=max(1, int(args.cfar_max_targets)),
    )


def _runtime_comparison(frame: Any, offline_rd: np.ndarray) -> dict[str, Any]:
    runtime = frame.load_npy("rd_complex", mmap_mode=None, required=False)
    if runtime is None:
        return {
            "available": False,
            "reason": (
                "Dataset 沒有 rd_complex artifact；目前 recorder 的可靠重算來源是 "
                "sensing_channel_pre_mti。"
            ),
        }
    runtime = np.asarray(runtime, dtype=np.complex128)
    offline = np.asarray(offline_rd, dtype=np.complex128)
    if runtime.shape != offline.shape:
        return {
            "available": True,
            "shape_match": False,
            "runtime_shape": list(runtime.shape),
            "offline_shape": list(offline.shape),
        }
    denominator = float(np.vdot(offline, offline).real)
    scale = 1.0 + 0.0j if denominator == 0.0 else np.vdot(offline, runtime) / denominator
    error = runtime - scale * offline
    runtime_energy = float(np.vdot(runtime, runtime).real)
    nmse = None if runtime_energy == 0.0 else float(np.vdot(error, error).real / runtime_energy)
    correlation_denominator = math.sqrt(
        max(0.0, float(np.vdot(runtime, runtime).real) * denominator)
    )
    correlation = (
        None if correlation_denominator == 0.0
        else float(abs(np.vdot(offline, runtime)) / correlation_denominator)
    )
    return {
        "available": True,
        "shape_match": True,
        "complex_correlation": correlation,
        "scale_real": float(scale.real),
        "scale_imag": float(scale.imag),
        "scale_aligned_nmse": nmse,
    }


def _plot_rd(
    path: Path,
    rd_complex: np.ndarray,
    ranges: np.ndarray,
    velocities: np.ndarray,
    detections: np.ndarray,
    title: str,
) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    shifted_rd = np.fft.fftshift(rd_complex, axes=0)
    shifted_velocity = np.fft.fftshift(velocities)
    rd_db = 20.0 * np.log10(np.maximum(np.abs(shifted_rd), 1.0e-12))
    fig, ax = plt.subplots(figsize=(10, 6), constrained_layout=True)
    image = ax.imshow(
        rd_db,
        origin="lower",
        aspect="auto",
        extent=[float(ranges[0]), float(ranges[-1]), float(shifted_velocity[0]), float(shifted_velocity[-1])],
        cmap="viridis",
    )
    if detections.size:
        shifted_rows = (detections[:, 0] + rd_complex.shape[0] // 2) % rd_complex.shape[0]
        ax.scatter(
            ranges[detections[:, 1]], shifted_velocity[shifted_rows],
            s=32, facecolors="none", edgecolors="red", linewidths=0.8,
        )
    ax.set_xlabel("Range (m)")
    ax.set_ylabel("Radial velocity (m/s)")
    ax.set_title(title)
    fig.colorbar(image, ax=ax, label="Magnitude (dB)")
    fig.savefig(path, dpi=160)
    plt.close(fig)


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    columns = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns or ["dataset_id"])
        writer.writeheader()
        writer.writerows(rows)


def analyze(selected: Path, output: Path, args: argparse.Namespace) -> dict[str, Any]:
    datasets = _load(selected)
    output.mkdir(parents=True, exist_ok=True)
    frame_rows: list[dict[str, Any]] = []
    target_rows: list[dict[str, Any]] = []
    plots: list[str] = []
    mti_filters: dict[tuple[str, str, int], OpenISACMTIFilter] = {}
    sensing_pairs = 0
    sensing_batches = 0

    for dataset in datasets:
        loader = dataset["loader"]
        for role in [role for role in loader.list_roles() if _is_sensing_role(role)]:
            for frame in loader.list_frames(role=role):
                if frame.metadata.get("record_kind") != schema.RECORD_KIND_SENSING_BATCH:
                    sensing_pairs += 1
                    continue
                sensing_batches += 1
                channel = frame.load_npy("sensing_channel_pre_mti", mmap_mode=None, required=False)
                if channel is None:
                    frame_rows.append(
                        {
                            "dataset_id": dataset["dataset_id"],
                            "role": role,
                            "frame": str(frame.path),
                            "error": "missing sensing_channel_pre_mti",
                        }
                    )
                    continue
                config = _radar_config(frame)
                generation = int(frame.identity.get("generation", 0))
                key = (str(dataset["root"]), role, generation)
                mti_filter = mti_filters.setdefault(key, OpenISACMTIFilter())
                radar = range_doppler_from_channel(
                    np.asarray(channel), config, mti_filter=mti_filter
                )
                rd = np.asarray(radar.rd_complex)
                magnitude = np.abs(rd)
                rd_db = 20.0 * np.log10(np.maximum(magnitude, 1.0e-12))
                peak_flat = int(np.argmax(magnitude))
                peak_row, peak_col = np.unravel_index(peak_flat, magnitude.shape)
                median = float(np.median(magnitude))
                peak_to_median_db = (
                    None if median <= 0.0
                    else 20.0 * math.log10(float(magnitude[peak_row, peak_col]) / median)
                )
                params = _cfar_params(rd.shape[0], rd.shape[1], args)
                shifted_rd_db = np.fft.fftshift(rd_db, axes=0)
                shifted_points, raw_hits, shown_hits, detector, cfar_stats = run_os_cfar_2d(
                    shifted_rd_db, params, dc_center_row=rd.shape[0] // 2
                )
                points = np.asarray(shifted_points, dtype=np.int32).copy()
                if points.size:
                    points[:, 0] = (
                        points[:, 0] - rd.shape[0] // 2
                    ) % rd.shape[0]
                range_step = (
                    None if radar.range_axis_m.size < 2
                    else float(np.median(np.diff(radar.range_axis_m)))
                )
                sorted_velocity = np.sort(radar.velocity_axis_mps)
                velocity_step = (
                    None if sorted_velocity.size < 2
                    else float(np.median(np.diff(sorted_velocity)))
                )
                comparison = _runtime_comparison(frame, rd)
                frame_row = {
                    "dataset_id": dataset["dataset_id"],
                    "role": role,
                    "local_capture_index": frame.index_entry["local_capture_index"],
                    "air_frame_seq": frame.identity.get("air_frame_seq"),
                    "generation": generation,
                    "slow_time_symbols": int(np.asarray(channel).shape[0]),
                    "channel_bins": int(np.asarray(channel).shape[1]),
                    "rd_doppler_bins": int(rd.shape[0]),
                    "rd_range_bins": int(rd.shape[1]),
                    "range_resolution_m": range_step,
                    "maximum_range_m": float(radar.range_axis_m[-1]),
                    "velocity_resolution_mps": velocity_step,
                    "minimum_velocity_mps": float(np.min(radar.velocity_axis_mps)),
                    "maximum_velocity_mps": float(np.max(radar.velocity_axis_mps)),
                    "peak_range_m": float(radar.range_axis_m[peak_col]),
                    "peak_velocity_mps": float(radar.velocity_axis_mps[peak_row]),
                    "peak_magnitude_db": float(rd_db[peak_row, peak_col]),
                    "peak_to_median_db": peak_to_median_db,
                    "detector": detector,
                    "cfar_raw_hits": int(raw_hits),
                    "cfar_reported_hits": int(shown_hits),
                    "runtime_rd_available": bool(comparison.get("available")),
                    "runtime_offline_correlation": comparison.get("complex_correlation"),
                    "runtime_offline_nmse": comparison.get("scale_aligned_nmse"),
                    "calibration_applied": bool(
                        frame.metadata.get("sensing", {}).get("calibration", {}).get("applied", False)
                    ),
                    "frame": str(frame.path),
                }
                frame_rows.append(frame_row)
                for point in np.asarray(points):
                    row_index, col_index = int(point[0]), int(point[1])
                    target_rows.append(
                        {
                            "dataset_id": dataset["dataset_id"],
                            "role": role,
                            "local_capture_index": frame.index_entry["local_capture_index"],
                            "range_m": float(radar.range_axis_m[col_index]),
                            "velocity_mps": float(radar.velocity_axis_mps[row_index]),
                            "magnitude_db": float(rd_db[row_index, col_index]),
                            "doppler_bin": row_index,
                            "range_bin": col_index,
                        }
                    )
                if not args.no_plots and len(plots) < max(0, int(args.max_plots)):
                    plot_path = output / (
                        f"rd_{dataset['dataset_id']}_{role}_"
                        f"{int(frame.index_entry['local_capture_index']):09d}.png"
                    )
                    _plot_rd(
                        plot_path, rd, radar.range_axis_m, radar.velocity_axis_mps,
                        np.asarray(points),
                        f"{dataset['dataset_id']} / {role} / frame {frame.index_entry['local_capture_index']}",
                    )
                    plots.append(str(plot_path))

    public_datasets = [{key: value for key, value in item.items() if key != "loader"} for item in datasets]
    report = {
        "analysis": "OpenISAC sensing recording",
        "selected_path": str(selected),
        "output_dir": str(output),
        "datasets": public_datasets,
        "sensing_pair_frames": sensing_pairs,
        "sensing_batch_frames": sensing_batches,
        "processed_batches": len([row for row in frame_rows if "error" not in row]),
        "failed_batches": len([row for row in frame_rows if "error" in row]),
        "detected_targets": len(target_rows),
        "frames": frame_rows,
        "targets": target_rows,
        "plots": plots,
        "metric_limits": {
            "detection_probability": "需要逐 frame target ground truth，目前 Dataset 未保存，故不虛構 Pd。",
            "false_alarm_probability": "需要標註空場或 ground truth mask，目前 Dataset 未保存。",
            "range_velocity_rmse": "需要真實 target range/velocity ground truth，目前 Dataset 未保存。",
            "runtime_rd": (
                "若 frame 沒有 rd_complex，仍可由 sensing_channel_pre_mti 完整重算 RD；"
                "report 會將 runtime/offline 比較標為 unavailable。"
            ),
        },
    }
    write_json(output / "sensing_report.json", report)
    _write_csv(output / "sensing_frame_metrics.csv", frame_rows)
    _write_csv(output / "sensing_targets.csv", target_rows)
    return report


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    selected = (
        args.recording.expanduser().resolve()
        if args.recording is not None
        else choose_directory("選擇 OpenISAC 實驗或 Dataset 資料夾")
    )
    output = (
        args.output.expanduser().resolve()
        if args.output is not None
        else default_output_dir(selected, "sensing")
    )
    try:
        report = analyze(selected, output, args)
    except Exception as exc:
        print(f"感測分析失敗：{exc}", file=sys.stderr)
        return 1
    print(f"感測分析完成：{output}")
    print(
        f"  batches={report['processed_batches']} failed={report['failed_batches']} "
        f"detections={report['detected_targets']} plots={len(report['plots'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
