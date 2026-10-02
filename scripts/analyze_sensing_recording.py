#!/usr/bin/env python3
"""Analyze every sensing batch available in one OpenISAC experiment."""

from __future__ import annotations

import argparse
import csv
import math
import shutil
import subprocess
import sys
from collections import defaultdict
from dataclasses import replace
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
    live_message,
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
    parser.add_argument(
        "--mode", choices=("auto", "monostatic", "bistatic"), default="auto",
        help=(
            "auto=分析選取範圍所有 sensing role；monostatic=只分析 BS 單站；"
            "bistatic=只分析 UE 雙站"
        ),
    )
    parser.add_argument("--no-plots", action="store_true", help="略過 RD PNG")
    parser.add_argument(
        "--no-open-plots",
        action="store_true",
        help="相容舊指令；感測分析現在一律不自動開啟圖片",
    )
    parser.add_argument("--no-videos", action="store_true", help="不將 RD 圖序列合併成影片")
    parser.add_argument(
        "--allow-anomalies",
        action="store_true",
        help="偵測到資料錯誤或不合理指標時仍以 exit code 0 結束",
    )
    parser.add_argument(
        "--plot-every-frames",
        type=int,
        default=5,
        help="每隔幾個 sensing frame 輸出一組 RD PNG；不限制總張數（預設 5）",
    )
    parser.add_argument(
        "--sync-correction",
        action=argparse.BooleanOptionalAction,
        default=True,
        help=(
            "Bi-Static 分析時，以每個 batch 的相干 LOS 峰修正同步漂移；"
            "使用 --no-sync-correction 可關閉（預設開啟）"
        ),
    )
    parser.add_argument("--cfar-alpha-db", type=float, default=18.5)
    parser.add_argument("--cfar-min-power-db", type=float, default=-80.0)
    parser.add_argument("--cfar-max-targets", type=int, default=8)
    parser.add_argument("--cfar-relative-peak-db", type=float, default=18.0)
    parser.add_argument(
        "--maximum-range-m",
        type=float,
        default=500.0,
        help="Maximum displayed and evaluated sensing range in metres (default: 500)",
    )
    parser.add_argument(
        "--maximum-absolute-velocity-mps",
        type=float,
        default=40.0,
        help="Maximum displayed and evaluated absolute velocity in m/s (default: 40)",
    )
    return parser.parse_args(argv)


def _is_sensing_role(role: str) -> bool:
    return role == schema.ROLE_UE_BISTATIC or schema.is_monostatic_role(role)


def _role_selected(role: str, mode: str) -> bool:
    if mode == "monostatic":
        return schema.is_monostatic_role(role)
    if mode == "bistatic":
        return role == schema.ROLE_UE_BISTATIC
    return _is_sensing_role(role)


def _load(selected: Path, mode: str = "auto") -> list[dict[str, Any]]:
    datasets: list[dict[str, Any]] = []
    inspected: list[dict[str, Any]] = []
    for root in discover_dataset_roots(selected):
        loader = DatasetLoader(root, validate=False)
        all_roles = loader.list_roles()
        profile = loader.manifest.get("profile")
        inspected.append(
            {
                "dataset_id": loader.manifest.get("dataset_id", root.name),
                "profile": profile,
                "roles": all_roles,
            }
        )
        roles = [role for role in all_roles if _role_selected(role, mode)]
        frames = [frame for role in roles for frame in loader.list_frames(role=role)]
        if not frames:
            continue
        datasets.append(
            {
                "root": str(root),
                "dataset_id": loader.manifest.get("dataset_id"),
                "status": loader.manifest.get("status"),
                "profile": profile,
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
        summaries = "; ".join(
            f"{item['dataset_id']} (profile={item['profile']!r}, "
            f"roles={item['roles'] or ['none']})"
            for item in inspected
        )
        tx_only = any(item["profile"] == "tx_only" for item in inspected)
        hint = (
            "偵測到 offline_recorder.profile='tx_only'；此 profile 只保存發射資料，"
            "不會保存回波，因此既有錄製無法事後重建感測結果。請將 BS 設為 "
            "profile: sensing_full 或 profile: isac_full 後重新錄製"
            if tx_only
            else "請確認錄製時已啟用 BS/UE sensing，並使用 sensing_full 或 isac_full profile"
        )
        if mode == "monostatic":
            hint = (
                f"{hint}。單站分析需要 bs_monostatic_rx_ch<N> role；"
                "請使用 BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml 並確認 sensing ch0/RX2 已啟動"
            )
        raise RuntimeError(
            "選取範圍內沒有 sensing role 的 committed frame。"
            f"{hint}。已檢查：{summaries}"
        )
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


def _cfar_params(
    rows: int,
    cols: int,
    args: argparse.Namespace,
    *,
    min_range_bin: int = 1,
) -> OsCfarParams:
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
        min_range_bin=max(1, min(cols - 1, int(min_range_bin))),
        dc_exclusion_bins=1,
        min_power_db=float(args.cfar_min_power_db),
        max_points=max(1, int(args.cfar_max_targets)),
        rank_percent=82.0,
        # Symmetric Hamming produces a roughly two-bin main lobe. Keep NMS
        # large enough to collapse one lobe, but not so large that two physical
        # targets separated by several bins are merged into one detection.
        suppress_doppler=4,
        suppress_range=4,
        relative_peak_floor_db=max(0.0, float(args.cfar_relative_peak_db)),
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


def _bistatic_reference_bin(
    dataset: dict[str, Any], frame: Any, role: str
) -> tuple[int, str]:
    if role != schema.ROLE_UE_BISTATIC:
        return 0, "absolute_round_trip_delay"
    sensing = frame.metadata.get("sensing", {})
    recorded = sensing.get("range_reference_bin")
    if isinstance(recorded, int) and recorded >= 0:
        return _range_fft_bin(frame, recorded), str(
            sensing.get("range_reference", "los_tracking_excess_path")
        )
    config_path = Path(str(dataset["root"])) / "configs" / "UE.yaml"
    try:
        import yaml

        config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        sync = config.get("sync_tracking", {})
        desired = int(sync.get("desired_peak_pos", 0))
        return _range_fft_bin(frame, max(0, desired)), "los_tracking_excess_path_from_config"
    except (ImportError, OSError, TypeError, ValueError):
        return 0, "legacy_unreferenced_delay"


def _range_fft_bin(frame: Any, time_domain_bin: int) -> int:
    """Map an FFT-size delay bin to a possibly zero-padded range-FFT bin."""

    ofdm = frame.metadata.get("ofdm", {})
    sensing = frame.metadata.get("sensing", {})
    try:
        fft_size = int(ofdm["fft_size"])
        range_fft_size = int(sensing.get("range_fft_size", fft_size))
    except (KeyError, TypeError, ValueError):
        return max(0, int(time_domain_bin))
    if fft_size <= 0 or range_fft_size <= 0:
        return max(0, int(time_domain_bin))
    return max(0, int(round(int(time_domain_bin) * range_fft_size / fft_size)))


def _estimate_los_reference_bin(
    channel_pre_mti: np.ndarray,
    config: RadarProcessingConfig,
    nominal_bin: int,
) -> tuple[int, float]:
    """Locate the coherent bistatic LOS delay close to the tracking setpoint."""

    channel = np.asarray(channel_pre_mti, dtype=np.complex64)
    if channel.ndim != 2 or channel.shape[0] == 0 or channel.shape[1] < config.fft_size:
        return nominal_bin, 0.0
    active = channel[:, : config.fft_size]
    if config.range_window:
        active = active * np.hamming(config.fft_size).astype(np.float32)[None, :]
    profiles = np.fft.ifft(
        active, n=int(config.range_fft_size or config.fft_size), axis=1
    )
    # Static LOS is coherent over slow time; moving target returns largely
    # cancel here. This is more stable than choosing the strongest post-MTI RD
    # bin and follows sync drift on both simulation and physical radios.
    coherent = np.abs(np.mean(profiles, axis=0))
    range_scale = float(config.range_fft_size or config.fft_size) / config.fft_size
    search_radius = max(
        int(round(8 * range_scale)),
        min(
            int(round(64 * range_scale)),
            int(round(int(config.cp_length) * range_scale / 2.0)),
        ),
    )
    start = max(0, int(nominal_bin) - search_radius)
    stop = min(coherent.size, int(nominal_bin) + search_radius + 1)
    if start >= stop or not np.isfinite(coherent[start:stop]).any():
        return nominal_bin, 0.0
    observed = start + int(np.nanargmax(coherent[start:stop]))
    background = float(np.nanmedian(coherent[start:stop]))
    peak = float(coherent[observed])
    confidence = float("inf") if background <= 0.0 and peak > 0.0 else (
        0.0 if background <= 0.0 else peak / background
    )
    return observed, confidence


def _resolution_metrics(
    config: RadarProcessingConfig,
    slow_time_symbols: int,
    range_axis_m: np.ndarray,
    velocity_axis_mps: np.ndarray,
) -> dict[str, float | None]:
    """Separate zero-padded bin spacing from physical sensing resolution."""

    ranges = np.asarray(range_axis_m, dtype=np.float64)
    velocities = np.sort(np.asarray(velocity_axis_mps, dtype=np.float64))
    range_spacing = (
        None if ranges.size < 2 else float(np.median(np.diff(ranges)))
    )
    velocity_spacing = (
        None if velocities.size < 2 else float(np.median(np.diff(velocities)))
    )
    range_fft_size = int(config.range_fft_size or config.fft_size)
    doppler_fft_size = int(config.doppler_fft_size or slow_time_symbols)
    return {
        "range_bin_spacing_m": range_spacing,
        "range_resolution_m": (
            None
            if range_spacing is None
            else range_spacing * range_fft_size / int(config.fft_size)
        ),
        "velocity_bin_spacing_mps": velocity_spacing,
        "velocity_resolution_mps": (
            None
            if velocity_spacing is None or slow_time_symbols <= 0
            else velocity_spacing * doppler_fft_size / slow_time_symbols
        ),
    }


def _select_recorded_rd_replay(
    config: RadarProcessingConfig,
    radar_on: Any,
    radar_off: Any,
    *,
    pre_mti_available: bool,
    post_mti_available: bool,
) -> tuple[Any, bool, str, str]:
    """Select the offline RD that matches the MTI state used at recording."""

    if config.enable_mti:
        if radar_on is None:
            raise ValueError("MTI-on RD is unavailable")
        return (
            radar_on,
            post_mti_available,
            (
                "sensing_channel_post_mti"
                if post_mti_available
                else "sensing_channel_pre_mti_stateful_reconstruction"
            ),
            "mti_on",
        )
    if radar_off is None:
        raise ValueError("MTI-off RD is unavailable")
    return (
        radar_off,
        post_mti_available or pre_mti_available,
        (
            "sensing_channel_post_mti"
            if post_mti_available
            else "sensing_channel_pre_mti_no_mti"
        ),
        "mti_off",
    )


def _plot_rd(
    path: Path,
    rd_complex: np.ndarray,
    ranges: np.ndarray,
    velocities: np.ndarray,
    detections: np.ndarray,
    title: str,
    *,
    maximum_range_m: float,
    maximum_absolute_velocity_mps: float,
) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    shifted_rd = np.fft.fftshift(rd_complex, axes=0)
    shifted_velocity = np.fft.fftshift(velocities)
    rd_db = 20.0 * np.log10(np.maximum(np.abs(shifted_rd), 1.0e-12))
    range_mask = (ranges >= 0.0) & (ranges <= maximum_range_m)
    velocity_mask = np.abs(shifted_velocity) <= maximum_absolute_velocity_mps
    if not np.any(range_mask) or not np.any(velocity_mask):
        raise ValueError("The requested range/velocity display window contains no RD bins")
    range_view = ranges[range_mask]
    velocity_view = shifted_velocity[velocity_mask]
    rd_view = rd_db[np.ix_(velocity_mask, range_mask)]
    fig, ax = plt.subplots(figsize=(10, 6), constrained_layout=True)
    image = ax.imshow(
        rd_view.T,
        origin="lower",
        aspect="auto",
        extent=[
            float(velocity_view[0]),
            float(velocity_view[-1]),
            float(range_view[0]),
            float(range_view[-1]),
        ],
        cmap="viridis",
    )
    if detections.size:
        shifted_rows = (detections[:, 0] + rd_complex.shape[0] // 2) % rd_complex.shape[0]
        ax.scatter(
            shifted_velocity[shifted_rows], ranges[detections[:, 1]],
            s=32, facecolors="none", edgecolors="red", linewidths=0.8,
        )
    ax.set_xlabel("Doppler / radial velocity (m/s)")
    ax.set_ylabel("Range (m)")
    ax.set_xlim(-maximum_absolute_velocity_mps, maximum_absolute_velocity_mps)
    ax.set_ylim(0.0, maximum_range_m)
    ax.set_title(title)
    fig.colorbar(image, ax=ax, label="Magnitude (dB)")
    fig.savefig(path, dpi=160)
    plt.close(fig)


def _evaluate_rd_view(
    rd_complex: np.ndarray,
    ranges: np.ndarray,
    velocities: np.ndarray,
    args: argparse.Namespace,
    *,
    min_range_bin: int,
    exclude_dc: bool = True,
) -> dict[str, Any]:
    """Run peak selection and CFAR only inside the requested physical view."""

    rd = np.asarray(rd_complex)
    ranges = np.asarray(ranges)
    velocities = np.asarray(velocities)
    range_mask = (ranges >= 0.0) & (ranges <= float(args.maximum_range_m))
    velocity_mask = np.abs(velocities) <= float(args.maximum_absolute_velocity_mps)
    if not np.any(range_mask) or not np.any(velocity_mask):
        raise ValueError("The requested range/velocity analysis window contains no RD bins")

    range_indices = np.flatnonzero(range_mask)
    velocity_indices = np.flatnonzero(velocity_mask)
    magnitude = np.abs(rd)
    rd_db = 20.0 * np.log10(np.maximum(magnitude, 1.0e-12))
    view_magnitude = magnitude[np.ix_(velocity_indices, range_indices)]
    local_peak = int(np.argmax(view_magnitude))
    local_row, local_col = np.unravel_index(local_peak, view_magnitude.shape)
    peak_row = int(velocity_indices[local_row])
    peak_col = int(range_indices[local_col])
    median = float(np.median(view_magnitude))

    shifted_rd_db = np.fft.fftshift(rd_db, axes=0)
    shifted_velocity = np.fft.fftshift(velocities)
    shifted_velocity_indices = np.flatnonzero(
        np.abs(shifted_velocity) <= float(args.maximum_absolute_velocity_mps)
    )
    params = _cfar_params(
        rd.shape[0], rd.shape[1], args,
        min_range_bin=max(int(min_range_bin), int(range_indices[0])),
    )
    if not exclude_dc:
        params = replace(params, dc_exclusion_bins=0)
    shifted_points, raw_hits, shown_hits, detector, cfar_stats = run_os_cfar_2d(
        shifted_rd_db,
        params,
        active_row_start=int(shifted_velocity_indices[0]),
        active_row_stop=int(shifted_velocity_indices[-1]) + 1,
        active_col_start=int(range_indices[0]),
        active_col_stop=int(range_indices[-1]) + 1,
        dc_center_row=rd.shape[0] // 2,
    )
    points = np.asarray(shifted_points, dtype=np.int32).copy()
    if points.size:
        points[:, 0] = (points[:, 0] - rd.shape[0] // 2) % rd.shape[0]
        peak_row, peak_col = int(points[0, 0]), int(points[0, 1])

    peak_to_median_db = (
        None
        if median <= 0.0
        else 20.0 * math.log10(float(magnitude[peak_row, peak_col]) / median)
    )
    detections = [
        {
            "range_m": float(ranges[int(point[1])]),
            "velocity_mps": float(velocities[int(point[0])]),
        }
        for point in points
    ]
    zero_velocity_width = max(
        0.5,
        float(np.median(np.diff(np.sort(velocities)))) if velocities.size > 1 else 0.5,
    )
    static_velocity_mask = np.abs(velocities) <= zero_velocity_width
    static_power = float(
        np.sum(np.square(magnitude[np.ix_(np.flatnonzero(static_velocity_mask), range_indices)]))
    )
    return {
        "points": points,
        "detections": detections,
        "magnitude": magnitude,
        "rd_db": rd_db,
        "median_magnitude": median,
        "peak_row": peak_row,
        "peak_col": peak_col,
        "peak_to_median_db": peak_to_median_db,
        "raw_hits": int(raw_hits),
        "shown_hits": int(shown_hits),
        "detector": detector,
        "cfar_stats": cfar_stats,
        "static_band_power_db": (
            None if static_power <= 0.0 else 10.0 * math.log10(static_power)
        ),
    }


def _concat_line(path: Path) -> str:
    """Return one ffconcat-safe file line for an absolute path."""

    escaped = str(path.resolve()).replace("'", "'\\''")
    return f"file '{escaped}'"


def _create_video_variants(
    output: Path,
    plot_groups: dict[tuple[str, str, str], list[Path]],
    *,
    ffmpeg: str | None = None,
    base_fps: float = 10.0,
    source_frame_step: int = 5,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Create one real-time (1x) MP4 for each Dataset/role plot sequence."""

    if not math.isfinite(base_fps) or base_fps <= 0.0:
        raise ValueError("video base_fps 必須是正有限值")
    if source_frame_step <= 0:
        raise ValueError("video source_frame_step 必須大於 0")
    executable = ffmpeg or shutil.which("ffmpeg")
    if not executable:
        warning = "找不到 ffmpeg；RD PNG 已保存，但未建立 1x 影片"
        live_message(warning, level="WARNING")
        return [], [warning]

    videos: list[dict[str, Any]] = []
    warnings: list[str] = []
    for (dataset_id, role, mti_mode), paths in sorted(plot_groups.items()):
        frames = [Path(path).resolve() for path in paths if Path(path).is_file()]
        if not frames:
            continue
        safe_dataset = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in dataset_id)
        safe_role = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in role)
        safe_mode = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in mti_mode)
        for speed in (1.0,):
            token = "1x"
            video_path = output / f"rd_video_{safe_dataset}_{safe_role}_{safe_mode}_{token}.mp4"
            concat_path = output / f".rd_video_{safe_dataset}_{safe_role}_{safe_mode}_{token}.ffconcat"
            # Only every Nth source frame is rendered. Hold each PNG for N
            # source-frame periods so the resulting timeline remains 1x.
            duration = float(source_frame_step) / base_fps
            lines = ["ffconcat version 1.0"]
            for frame in frames:
                lines.extend((_concat_line(frame), f"duration {duration:.9f}"))
            # ffmpeg ignores the last duration unless the last frame is repeated.
            lines.append(_concat_line(frames[-1]))
            concat_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            command = [
                executable,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_path),
                "-vf",
                "scale=trunc(iw/2)*2:trunc(ih/2)*2,fps=10",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(video_path),
            ]
            try:
                subprocess.run(command, check=True, capture_output=True, text=True)
                if not video_path.is_file() or video_path.stat().st_size <= 0:
                    raise RuntimeError("ffmpeg 未產生非空影片")
                item = {
                    "dataset_id": dataset_id,
                    "role": role,
                    "mti_mode": mti_mode,
                    "speed": speed,
                    "source_frame_step": source_frame_step,
                    "frame_count": len(frames),
                    "path": str(video_path),
                }
                videos.append(item)
                live_message(
                    f"RD 影片 {speed:g}x：{video_path}", level="PLOT"
                )
            except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
                detail = getattr(exc, "stderr", None)
                warning = f"{dataset_id}/{role} {speed:g}x RD 影片建立失敗：{detail or exc}"
                warnings.append(warning)
                live_message(warning, level="WARNING")
            finally:
                concat_path.unlink(missing_ok=True)
    return videos, warnings


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    columns = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns or ["dataset_id"])
        writer.writeheader()
        writer.writerows(rows)


def _simulation_truth(dataset: dict[str, Any], role: str) -> list[dict[str, float]]:
    """Read the immutable BS.yaml snapshot that drove ChannelSimulator."""

    config_path = Path(str(dataset["root"])) / "configs" / "BS.yaml"
    if not config_path.is_file():
        return []
    try:
        import yaml
        document = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except (ImportError, OSError, ValueError):
        return []
    simulation = document.get("simulation", {})
    if not isinstance(simulation, dict):
        return []
    field = "targets" if schema.is_monostatic_role(role) else "bistatic_targets"
    values = simulation.get(field)
    if not values and field == "bistatic_targets":
        values = simulation.get("targets")
    if not isinstance(values, list):
        return []
    truth: list[dict[str, float]] = []
    for target in values:
        if not isinstance(target, dict):
            continue
        try:
            truth.append(
                {
                    "range_m": float(target["range_m"]),
                    "velocity_mps": float(target["velocity_mps"]),
                    "gain_db": float(target.get("gain_db", 0.0)),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    return truth


def _associate_truth(
    detections: list[dict[str, Any]],
    truth: list[dict[str, float]],
    *,
    range_resolution_m: float,
    velocity_resolution_mps: float,
) -> dict[str, Any]:
    range_gate = max(1.0, 2.5 * abs(range_resolution_m))
    velocity_gate = max(0.5, 2.5 * abs(velocity_resolution_mps))
    available = set(range(len(detections)))
    matches: list[dict[str, float]] = []
    for expected in truth:
        candidates: list[tuple[float, int]] = []
        for index in available:
            observed = detections[index]
            range_error = float(observed["range_m"]) - expected["range_m"]
            velocity_error = float(observed["velocity_mps"]) - expected["velocity_mps"]
            if abs(range_error) <= range_gate and abs(velocity_error) <= velocity_gate:
                normalized = math.hypot(range_error / range_gate, velocity_error / velocity_gate)
                candidates.append((normalized, index))
        if not candidates:
            continue
        _, chosen = min(candidates)
        available.remove(chosen)
        observed = detections[chosen]
        matches.append(
            {
                "range_error_m": float(observed["range_m"]) - expected["range_m"],
                "velocity_error_mps": float(observed["velocity_mps"]) - expected["velocity_mps"],
            }
        )
    return {
        "truth_targets": len(truth),
        "matched_truth_targets": len(matches),
        "false_detections": len(available),
        "range_gate_m": range_gate,
        "velocity_gate_mps": velocity_gate,
        "matches": matches,
    }


def _consolidate_tracks(target_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge repeated per-frame detections into physical target tracks."""

    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in target_rows:
        grouped[(str(row["dataset_id"]), str(row["role"]))].append(row)
    tracks: list[dict[str, Any]] = []
    for (dataset_id, role), rows in grouped.items():
        role_tracks: list[dict[str, Any]] = []
        for row in sorted(rows, key=lambda value: float(value["magnitude_db"]), reverse=True):
            range_gate = max(1.0, 2.5 * abs(float(row.get("range_resolution_m") or 1.0)))
            velocity_gate = max(0.5, 2.5 * abs(float(row.get("velocity_resolution_mps") or 0.5)))
            chosen = None
            for track in role_tracks:
                if (
                    abs(float(row["range_m"]) - float(track["range_m"])) <= range_gate
                    and abs(float(row["velocity_mps"]) - float(track["velocity_mps"])) <= velocity_gate
                ):
                    chosen = track
                    break
            if chosen is None:
                chosen = {
                    "dataset_id": dataset_id,
                    "role": role,
                    "range_m": float(row["range_m"]),
                    "velocity_mps": float(row["velocity_mps"]),
                    "peak_magnitude_db": float(row["magnitude_db"]),
                    "observations": 0,
                    "frame_ids": set(),
                    "_range_sum": 0.0,
                    "_velocity_sum": 0.0,
                }
                role_tracks.append(chosen)
            frame_id = str(row["frame"])
            if frame_id in chosen["frame_ids"]:
                continue
            chosen["frame_ids"].add(frame_id)
            chosen["observations"] += 1
            chosen["_range_sum"] += float(row["range_m"])
            chosen["_velocity_sum"] += float(row["velocity_mps"])
            chosen["range_m"] = chosen["_range_sum"] / chosen["observations"]
            chosen["velocity_mps"] = chosen["_velocity_sum"] / chosen["observations"]
            chosen["peak_magnitude_db"] = max(
                chosen["peak_magnitude_db"], float(row["magnitude_db"])
            )
        for track in role_tracks:
            track.pop("_range_sum", None)
            track.pop("_velocity_sum", None)
            track["frames_observed"] = len(track.pop("frame_ids"))
            tracks.append(track)
    tracks.sort(key=lambda item: (item["dataset_id"], item["role"], -item["frames_observed"]))
    return tracks


def _truth_summary(frame_rows: list[dict[str, Any]]) -> dict[str, Any]:
    evaluations = [row.get("truth_evaluation") for row in frame_rows]
    evaluations = [value for value in evaluations if isinstance(value, dict)]
    truth_total = sum(int(value["truth_targets"]) for value in evaluations)
    matched = sum(int(value["matched_truth_targets"]) for value in evaluations)
    false = sum(int(value["false_detections"]) for value in evaluations)
    errors = [match for value in evaluations for match in value.get("matches", [])]
    range_rmse = (
        None
        if not errors
        else math.sqrt(sum(float(value["range_error_m"]) ** 2 for value in errors) / len(errors))
    )
    velocity_rmse = (
        None
        if not errors
        else math.sqrt(sum(float(value["velocity_error_mps"]) ** 2 for value in errors) / len(errors))
    )
    return {
        "available": bool(evaluations),
        "truth_target_observations": truth_total,
        "matched_truth_target_observations": matched,
        "detection_probability": None if truth_total == 0 else matched / truth_total,
        "false_detection_observations": false,
        "range_rmse_m": range_rmse,
        "velocity_rmse_mps": velocity_rmse,
    }


def _sensing_anomalies(
    datasets: list[dict[str, Any]], frame_rows: list[dict[str, Any]], tracks: list[dict[str, Any]]
) -> list[dict[str, str]]:
    anomalies: list[dict[str, str]] = []

    def add(code: str, message: str, severity: str = "error") -> None:
        anomalies.append({"severity": severity, "code": code, "message": message})
        live_message(message, level="ERROR" if severity == "error" else "WARNING")

    for dataset in datasets:
        dataset_id = str(dataset.get("dataset_id"))
        if dataset.get("status") != "complete":
            add("dataset_not_complete", f"{dataset_id} status={dataset.get('status')!r}，不是 complete")
        for issue in dataset.get("validation_issues", []):
            if issue.get("severity") == "error":
                add("dataset_validation_error", f"{dataset_id} 驗證錯誤：{issue.get('message')}")
        stats = dataset.get("recorder_stats")
        if not isinstance(stats, dict):
            add("missing_recorder_stats", f"{dataset_id} 缺少 recorder_stats.json")
        else:
            for field in ("frames_dropped_queue_full", "writer_failures", "events_dropped_queue_full"):
                value = int(stats.get(field, 0) or 0)
                if value:
                    add("recorder_drop_or_failure", f"{dataset_id} {field}={value}")

    successful = [row for row in frame_rows if "error" not in row]
    # The CLI explicitly accepts a single Dataset. Analyze whichever sensing
    # endpoint(s) were selected instead of treating an intentionally absent BS
    # or UE as a corrupt recording (for example, one-N310 monostatic capture).
    for side, predicate in (
        ("BS", lambda role: schema.is_monostatic_role(role)),
        ("UE", lambda role: role == schema.ROLE_UE_BISTATIC),
    ):
        rows = [row for row in successful if predicate(str(row["role"]))]
        if not rows:
            continue
        unavailable = sum(not bool(row.get("runtime_rd_available")) for row in rows)
        if unavailable:
            add(
                "runtime_rd_missing",
                f"{side} 端有 {unavailable}/{len(rows)} 個 batch 缺少 runtime rd_complex；"
                "離線 RD 仍可重算，但無法比較 runtime/offline",
                severity="warning",
            )
        for row in rows:
            correlation = row.get("runtime_offline_correlation")
            if (
                row.get("exact_replay_input") is True
                and correlation is not None
                and float(correlation) < 0.999
            ):
                add(
                    "runtime_rd_mismatch",
                    f"{row['role']} frame={row['local_capture_index']} runtime/offline correlation={correlation}",
                )
                break
        legacy = sum(row.get("exact_replay_input") is not True for row in rows)
        if legacy:
            add(
                "post_mti_state_missing",
                f"{side} 端有 {legacy}/{len(rows)} 個舊式 batch 缺少 sensing_channel_post_mti；"
                "可重算 RD，但無法宣稱與錄影時 MTI 狀態精確一致",
                severity="warning",
            )

    failed = [row for row in frame_rows if "error" in row]
    if failed:
        add("failed_batches", f"有 {len(failed)} 個 sensing batch 分析失敗")

    truth = _truth_summary(successful)
    if truth["available"]:
        probability = truth["detection_probability"]
        if probability is not None and probability < 0.50:
            add("low_detection_probability", f"模擬 ground-truth Pd={probability:.1%} 低於 50%")
        false = int(truth["false_detection_observations"])
        matched = int(truth["matched_truth_target_observations"])
        if false > max(10, matched * 2):
            add(
                "excess_false_detections",
                f"CFAR false detections={false}，明顯高於 matched truth={matched}",
            )
    for side, predicate in (
        ("BS", lambda role: schema.is_monostatic_role(role)),
        ("UE", lambda role: role == schema.ROLE_UE_BISTATIC),
    ):
        side_truth = _truth_summary(
            [row for row in successful if predicate(str(row.get("role", "")))]
        )
        probability = side_truth.get("detection_probability")
        if probability is not None and float(probability) < 0.50:
            add(
                "low_side_detection_probability",
                f"{side} 端模擬 ground-truth Pd={float(probability):.1%} 低於 50%",
            )
    if len(tracks) > max(32, len({row["role"] for row in successful}) * 16):
        add("too_many_tracks", f"跨 frame 合併後仍有 {len(tracks)} 條 tracks，CFAR/場景可能不合理")
    return anomalies


def _node_sensing_report(
    side: str,
    frame_rows: list[dict[str, Any]],
    target_rows: list[dict[str, Any]],
    tracks: list[dict[str, Any]],
    plots: list[str],
    videos: list[dict[str, Any]],
    mti_comparison_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    if side == "bs":
        predicate = lambda role: schema.is_monostatic_role(role)
    else:
        predicate = lambda role: role == schema.ROLE_UE_BISTATIC
    frames = [row for row in frame_rows if predicate(str(row.get("role", "")))]
    targets = [row for row in target_rows if predicate(str(row.get("role", "")))]
    local_tracks = [row for row in tracks if predicate(str(row.get("role", "")))]
    local_mti_comparison = [
        row
        for row in mti_comparison_rows
        if predicate(str(row.get("role", "")))
    ]
    role_names = sorted({str(row.get("role")) for row in frames})
    return {
        "analysis": f"OpenISAC {side.upper()} sensing performance",
        "roles": role_names,
        "processed_batches": len([row for row in frames if "error" not in row]),
        "failed_batches": len([row for row in frames if "error" in row]),
        "detection_observations": len(targets),
        "detected_tracks": len(local_tracks),
        "truth_metrics": _truth_summary(frames),
        "truth_metrics_by_mti": {
            "mti_on": _truth_summary(frames),
            "mti_off": _truth_summary(
                [
                    {**row, "truth_evaluation": row.get("truth_evaluation_mti_off")}
                    for row in frames
                    if row.get("truth_evaluation_mti_off") is not None
                ]
            ),
        },
        "mti_comparison": local_mti_comparison,
        "frames": frames,
        "tracks": local_tracks,
        "plots": [path for path in plots if any(role in path for role in role_names)],
        "videos": [item for item in videos if item.get("role") in role_names],
    }


def _evaluate_truth_for_mode(
    detections: list[dict[str, Any]],
    truth_targets: list[dict[str, float]],
    *,
    range_step: float | None,
    velocity_step: float | None,
    mti_enabled: bool,
) -> dict[str, Any] | None:
    if not truth_targets or range_step is None or velocity_step is None:
        return None
    evaluable_truth = list(truth_targets)
    suppressed_truth: list[dict[str, float]] = []
    if mti_enabled:
        static_gate = max(1.0e-6, 0.5 * abs(velocity_step))
        suppressed_truth = [
            target
            for target in evaluable_truth
            if abs(float(target["velocity_mps"])) < static_gate
        ]
        evaluable_truth = [
            target
            for target in evaluable_truth
            if abs(float(target["velocity_mps"])) >= static_gate
        ]
    result = _associate_truth(
        detections,
        evaluable_truth,
        range_resolution_m=range_step,
        velocity_resolution_mps=velocity_step,
    )
    result["configured_truth_targets"] = len(truth_targets)
    result["mti_suppressed_truth_targets"] = len(suppressed_truth)
    return result


def analyze(selected: Path, output: Path, args: argparse.Namespace) -> dict[str, Any]:
    for name in ("maximum_range_m", "maximum_absolute_velocity_mps"):
        value = float(getattr(args, name))
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError(f"{name} must be finite and greater than zero")
    if int(args.plot_every_frames) <= 0:
        raise ValueError("plot_every_frames must be greater than zero")
    live_message(f"載入感測 Dataset：{selected}", level="PROGRESS")
    datasets = _load(selected, args.mode)
    output.mkdir(parents=True, exist_ok=True)
    frame_rows: list[dict[str, Any]] = []
    target_rows: list[dict[str, Any]] = []
    mti_comparison_rows: list[dict[str, Any]] = []
    plots: list[str] = []
    plot_groups: dict[tuple[str, str, str], list[Path]] = defaultdict(list)
    mti_filters: dict[tuple[str, str, int], OpenISACMTIFilter] = {}
    sensing_pairs = 0
    sensing_batches = 0
    role_sensing_ordinals: dict[tuple[str, str], int] = defaultdict(int)

    for dataset in datasets:
        loader = dataset["loader"]
        for role in [
            role for role in loader.list_roles() if _role_selected(role, args.mode)
        ]:
            live_message(
                f"開始處理 {dataset['dataset_id']} / {role}", level="PROGRESS"
            )
            truth_targets = _simulation_truth(dataset, role)
            for frame in loader.list_frames(role=role):
                if frame.metadata.get("record_kind") != schema.RECORD_KIND_SENSING_BATCH:
                    sensing_pairs += 1
                    continue
                sensing_batches += 1
                role_key = (str(dataset["dataset_id"]), role)
                sensing_ordinal = role_sensing_ordinals[role_key]
                role_sensing_ordinals[role_key] += 1
                channel_pre_mti = frame.load_npy(
                    "sensing_channel_pre_mti", mmap_mode=None, required=False
                )
                channel_post_mti = frame.load_npy(
                    "sensing_channel_post_mti", mmap_mode=None, required=False
                )
                if channel_pre_mti is None and channel_post_mti is None:
                    frame_rows.append(
                        {
                            "dataset_id": dataset["dataset_id"],
                            "role": role,
                            "frame": str(frame.path),
                            "error": (
                                "missing sensing_channel_pre_mti and "
                                "sensing_channel_post_mti"
                            ),
                        }
                    )
                    continue
                config = _radar_config(frame)
                generation = int(frame.identity.get("generation", 0))
                pre_mti_array = (
                    None if channel_pre_mti is None else np.asarray(channel_pre_mti)
                )
                post_mti_array = (
                    None if channel_post_mti is None else np.asarray(channel_post_mti)
                )
                analysis_channel = (
                    pre_mti_array if pre_mti_array is not None else post_mti_array
                )
                key = (str(dataset["root"]), role, generation)
                mti_filter = mti_filters.setdefault(key, OpenISACMTIFilter(
                    steady_state=frame.metadata.get("sensing", {}).get(
                        "mti_initialization") == "first_sample_constant"))
                radar_post = (
                    None
                    if post_mti_array is None
                    else range_doppler_from_channel(
                        post_mti_array, replace(config, enable_mti=False)
                    )
                )
                radar_on = None
                radar_off = None
                if pre_mti_array is not None:
                    if config.enable_mti and radar_post is not None:
                        radar_on = radar_post
                        # Preserve state continuity in case a later legacy batch
                        # lacks the exact post-MTI artifact.
                        mti_filter.apply(pre_mti_array[:, : config.fft_size])
                    else:
                        radar_on = range_doppler_from_channel(
                            pre_mti_array,
                            replace(config, enable_mti=True),
                            mti_filter=mti_filter,
                        )
                    radar_off = (
                        radar_post
                        if not config.enable_mti and radar_post is not None
                        else range_doppler_from_channel(
                            pre_mti_array, replace(config, enable_mti=False)
                        )
                    )
                elif config.enable_mti:
                    radar_on = radar_post
                else:
                    radar_off = radar_post
                    radar_on = range_doppler_from_channel(
                        post_mti_array,
                        replace(config, enable_mti=True),
                        mti_filter=mti_filter,
                    )
                recorded_radar, exact_replay_input, replay_source, runtime_mode = (
                    _select_recorded_rd_replay(
                        config,
                        radar_on,
                        radar_off,
                        pre_mti_available=pre_mti_array is not None,
                        post_mti_available=post_mti_array is not None,
                    )
                )
                rd = np.asarray(radar_on.rd_complex)
                nominal_reference_bin, range_reference = _bistatic_reference_bin(
                    dataset, frame, role
                )
                reference_bin = nominal_reference_bin
                reference_confidence = None
                sync_correction_applied = False
                if (
                    args.sync_correction
                    and role == schema.ROLE_UE_BISTATIC
                    and channel_pre_mti is not None
                ):
                    observed_bin, reference_confidence = _estimate_los_reference_bin(
                        np.asarray(channel_pre_mti), config, nominal_reference_bin
                    )
                    if reference_confidence >= 3.0:
                        reference_bin = observed_bin
                        range_reference = "observed_coherent_los_per_batch"
                        sync_correction_applied = True
                reference_bin = min(reference_bin, rd.shape[1] - 1)
                reference_range_m = float(radar_on.range_axis_m[reference_bin])
                range_axis_m = np.asarray(radar_on.range_axis_m) - reference_range_m
                resolutions = _resolution_metrics(
                    config,
                    int(analysis_channel.shape[0]),
                    range_axis_m,
                    radar_on.velocity_axis_mps,
                )
                range_step = resolutions["range_resolution_m"]
                velocity_step = resolutions["velocity_resolution_mps"]
                minimum_detection_bin = reference_bin + 2 if reference_bin else 1
                mti_on = _evaluate_rd_view(
                    rd,
                    range_axis_m,
                    radar_on.velocity_axis_mps,
                    args,
                    min_range_bin=minimum_detection_bin,
                    exclude_dc=True,
                )
                mti_off = (
                    None
                    if radar_off is None
                    else _evaluate_rd_view(
                        np.asarray(radar_off.rd_complex),
                        range_axis_m,
                        radar_off.velocity_axis_mps,
                        args,
                        min_range_bin=minimum_detection_bin,
                        exclude_dc=False,
                    )
                )
                points = np.asarray(mti_on["points"])
                magnitude = np.asarray(mti_on["magnitude"])
                rd_db = np.asarray(mti_on["rd_db"])
                reported_peak_row = int(mti_on["peak_row"])
                reported_peak_col = int(mti_on["peak_col"])
                shown_hits = int(mti_on["shown_hits"])
                comparison = _runtime_comparison(
                    frame, np.asarray(recorded_radar.rd_complex)
                )
                comparison["exact_input_state"] = exact_replay_input
                truth_evaluation = _evaluate_truth_for_mode(
                    mti_on["detections"],
                    truth_targets,
                    range_step=range_step,
                    velocity_step=velocity_step,
                    mti_enabled=True,
                )
                truth_evaluation_mti_off = (
                    None
                    if mti_off is None
                    else _evaluate_truth_for_mode(
                        mti_off["detections"],
                        truth_targets,
                        range_step=range_step,
                        velocity_step=velocity_step,
                        mti_enabled=False,
                    )
                )
                static_suppression_db = None
                if (
                    mti_off is not None
                    and mti_off["static_band_power_db"] is not None
                    and mti_on["static_band_power_db"] is not None
                ):
                    static_suppression_db = float(mti_off["static_band_power_db"]) - float(
                        mti_on["static_band_power_db"]
                    )
                frame_row = {
                    "dataset_id": dataset["dataset_id"],
                    "role": role,
                    "local_capture_index": frame.index_entry["local_capture_index"],
                    "air_frame_seq": frame.identity.get("air_frame_seq"),
                    "generation": generation,
                    "slow_time_symbols": int(analysis_channel.shape[0]),
                    "channel_bins": int(analysis_channel.shape[1]),
                    "rd_doppler_bins": int(rd.shape[0]),
                    "rd_range_bins": int(rd.shape[1]),
                    "range_resolution_m": range_step,
                    "range_bin_spacing_m": resolutions["range_bin_spacing_m"],
                    "minimum_range_m": 0.0,
                    "maximum_range_m": float(args.maximum_range_m),
                    "range_reference_bin": reference_bin,
                    "nominal_range_reference_bin": nominal_reference_bin,
                    "range_reference_confidence": reference_confidence,
                    "range_reference_m": reference_range_m,
                    "range_reference": range_reference,
                    "sync_correction_enabled": bool(args.sync_correction),
                    "sync_correction_applied": sync_correction_applied,
                    "velocity_resolution_mps": velocity_step,
                    "velocity_bin_spacing_mps": resolutions[
                        "velocity_bin_spacing_mps"
                    ],
                    "minimum_velocity_mps": -float(args.maximum_absolute_velocity_mps),
                    "maximum_velocity_mps": float(args.maximum_absolute_velocity_mps),
                    "peak_range_m": float(range_axis_m[reported_peak_col]),
                    "peak_velocity_mps": float(
                        radar_on.velocity_axis_mps[reported_peak_row]
                    ),
                    "peak_magnitude_db": float(
                        rd_db[reported_peak_row, reported_peak_col]
                    ),
                    "peak_to_median_db": mti_on["peak_to_median_db"],
                    "detector": mti_on["detector"],
                    "cfar_raw_hits": int(mti_on["raw_hits"]),
                    "cfar_reported_hits": int(shown_hits),
                    "mti_on_static_band_power_db": mti_on["static_band_power_db"],
                    "mti_off_static_band_power_db": (
                        None if mti_off is None else mti_off["static_band_power_db"]
                    ),
                    "mti_static_suppression_db": static_suppression_db,
                    "runtime_rd_available": bool(comparison.get("available")),
                    "runtime_offline_correlation": comparison.get("complex_correlation"),
                    "runtime_offline_nmse": comparison.get("scale_aligned_nmse"),
                    "exact_replay_input": exact_replay_input,
                    "replay_source": replay_source,
                    "recorded_mti_enabled": bool(config.enable_mti),
                    "runtime_comparison_mode": runtime_mode,
                    "truth_evaluation": truth_evaluation,
                    "truth_evaluation_mti_off": truth_evaluation_mti_off,
                    "calibration_applied": bool(
                        frame.metadata.get("sensing", {}).get("calibration", {}).get("applied", False)
                    ),
                    "frame": str(frame.path),
                }
                frame_rows.append(frame_row)
                live_message(
                    f"{role} frame={frame.index_entry['local_capture_index']} "
                    f"peak=({frame_row['peak_range_m']:.3f} m, "
                    f"{frame_row['peak_velocity_mps']:.3f} m/s) "
                    f"MTI_ON_CFAR={shown_hits} "
                    f"MTI_OFF_CFAR={None if mti_off is None else mti_off['shown_hits']} "
                    f"static_suppression={static_suppression_db} dB "
                    f"runtime_RD={frame_row['runtime_rd_available']}",
                    level="INFO",
                )
                for point in np.asarray(points):
                    row_index, col_index = int(point[0]), int(point[1])
                    target_rows.append(
                        {
                            "dataset_id": dataset["dataset_id"],
                            "role": role,
                            "local_capture_index": frame.index_entry["local_capture_index"],
                            "range_m": float(range_axis_m[col_index]),
                            "velocity_mps": float(radar_on.velocity_axis_mps[row_index]),
                            "magnitude_db": float(rd_db[row_index, col_index]),
                            "doppler_bin": row_index,
                            "range_bin": col_index,
                            "range_resolution_m": range_step,
                            "range_bin_spacing_m": resolutions[
                                "range_bin_spacing_m"
                            ],
                            "velocity_resolution_mps": velocity_step,
                            "velocity_bin_spacing_mps": resolutions[
                                "velocity_bin_spacing_mps"
                            ],
                            "frame": str(frame.path),
                            "mti_mode": "mti_on",
                        }
                    )
                mti_comparison_rows.append(
                    {
                        "dataset_id": dataset["dataset_id"],
                        "role": role,
                        "local_capture_index": frame.index_entry["local_capture_index"],
                        "mti_on_cfar_hits": shown_hits,
                        "mti_off_cfar_hits": None if mti_off is None else mti_off["shown_hits"],
                        "mti_on_peak_range_m": float(range_axis_m[reported_peak_col]),
                        "mti_on_peak_velocity_mps": float(
                            radar_on.velocity_axis_mps[reported_peak_row]
                        ),
                        "mti_off_peak_range_m": (
                            None
                            if mti_off is None
                            else float(range_axis_m[int(mti_off["peak_col"])])
                        ),
                        "mti_off_peak_velocity_mps": (
                            None
                            if mti_off is None
                            else float(
                                radar_off.velocity_axis_mps[int(mti_off["peak_row"])]
                            )
                        ),
                        "mti_on_static_band_power_db": mti_on["static_band_power_db"],
                        "mti_off_static_band_power_db": (
                            None if mti_off is None else mti_off["static_band_power_db"]
                        ),
                        "static_suppression_db": static_suppression_db,
                        "frame": str(frame.path),
                    }
                )
                plot_modes = [("mti_on", radar_on, mti_on)]
                if radar_off is not None and mti_off is not None:
                    plot_modes.append(("mti_off", radar_off, mti_off))
                for mti_mode, current_radar, current_result in plot_modes:
                    plot_key = (str(dataset["dataset_id"]), role, mti_mode)
                    if (
                        args.no_plots
                        or sensing_ordinal % int(args.plot_every_frames) != 0
                    ):
                        continue
                    plot_path = output / (
                        f"rd_{dataset['dataset_id']}_{role}_{mti_mode}_"
                        f"{int(frame.index_entry['local_capture_index']):09d}.png"
                    )
                    _plot_rd(
                        plot_path,
                        np.asarray(current_radar.rd_complex),
                        range_axis_m,
                        current_radar.velocity_axis_mps,
                        np.asarray(current_result["points"]),
                        f"{dataset['dataset_id']} / {role} / {mti_mode.upper()} / "
                        f"frame {frame.index_entry['local_capture_index']}",
                        maximum_range_m=float(args.maximum_range_m),
                        maximum_absolute_velocity_mps=float(
                            args.maximum_absolute_velocity_mps
                        ),
                    )
                    plots.append(str(plot_path))
                    plot_groups[plot_key].append(plot_path)

    videos: list[dict[str, Any]] = []
    video_warnings: list[str] = []
    if not args.no_plots and not args.no_videos:
        videos, video_warnings = _create_video_variants(
            output,
            plot_groups,
            source_frame_step=int(args.plot_every_frames),
        )

    tracks = _consolidate_tracks(target_rows)
    truth_metrics = _truth_summary(frame_rows)
    truth_metrics_by_mti = {
        "mti_on": truth_metrics,
        "mti_off": _truth_summary(
            [
                {**row, "truth_evaluation": row.get("truth_evaluation_mti_off")}
                for row in frame_rows
                if row.get("truth_evaluation_mti_off") is not None
            ]
        ),
    }
    mti_summary: dict[str, dict[str, Any]] = {}
    for role in sorted({str(row["role"]) for row in mti_comparison_rows}):
        role_rows = [row for row in mti_comparison_rows if row["role"] == role]
        suppression_values = [
            float(row["static_suppression_db"])
            for row in role_rows
            if row.get("static_suppression_db") is not None
            and math.isfinite(float(row["static_suppression_db"]))
        ]
        off_hit_values = [
            int(row["mti_off_cfar_hits"])
            for row in role_rows
            if row.get("mti_off_cfar_hits") is not None
        ]
        mti_summary[role] = {
            "compared_batches": len(role_rows),
            "median_static_suppression_db": (
                None if not suppression_values else float(np.median(suppression_values))
            ),
            "mean_mti_on_cfar_hits": (
                None
                if not role_rows
                else float(np.mean([row["mti_on_cfar_hits"] for row in role_rows]))
            ),
            "mean_mti_off_cfar_hits": (
                None if not off_hit_values else float(np.mean(off_hit_values))
            ),
        }
        live_message(
            f"{role}: MTI comparison batches={len(role_rows)} "
            f"median static suppression={mti_summary[role]['median_static_suppression_db']} dB",
            level="INFO",
        )
    anomalies = _sensing_anomalies(datasets, frame_rows, tracks)
    node_reports: dict[str, dict[str, Any]] = {}
    if args.mode != "bistatic":
        node_reports["bs"] = _node_sensing_report(
            "bs", frame_rows, target_rows, tracks, plots, videos, mti_comparison_rows
        )
    if args.mode != "monostatic":
        node_reports["ue"] = _node_sensing_report(
            "ue", frame_rows, target_rows, tracks, plots, videos, mti_comparison_rows
        )
    public_datasets = [{key: value for key, value in item.items() if key != "loader"} for item in datasets]
    report = {
        "analysis": "OpenISAC sensing recording",
        "measurement_paths": {
            "monostatic": "Monostatic: BS → Target → BS",
            "bistatic": "Bistatic: BS → Target → UE",
        },
        "analysis_mode": args.mode,
        "analysis_options": {
            "plot_every_frames": int(args.plot_every_frames),
            "plot_limit": None,
            "video_speed": 1.0,
            "sync_correction_enabled": bool(args.sync_correction),
        },
        "selected_path": str(selected),
        "output_dir": str(output),
        "datasets": public_datasets,
        "sensing_pair_frames": sensing_pairs,
        "sensing_batch_frames": sensing_batches,
        "processed_batches": len([row for row in frame_rows if "error" not in row]),
        "failed_batches": len([row for row in frame_rows if "error" in row]),
        "detection_observations": len(target_rows),
        "detected_tracks": len(tracks),
        "frames": frame_rows,
        "targets": target_rows,
        "tracks": tracks,
        "truth_metrics": truth_metrics,
        "truth_metrics_by_mti": truth_metrics_by_mti,
        "mti_comparison": mti_comparison_rows,
        "mti_summary": mti_summary,
        "analysis_window": {
            "minimum_range_m": 0.0,
            "maximum_range_m": float(args.maximum_range_m),
            "minimum_velocity_mps": -float(args.maximum_absolute_velocity_mps),
            "maximum_velocity_mps": float(args.maximum_absolute_velocity_mps),
        },
        "plots": plots,
        "videos": videos,
        "video_warnings": video_warnings,
        "node_reports": {
            side: str(output / f"{side}_sensing_report.json")
            for side in node_reports
        },
        "anomalies": anomalies,
        "health_ok": not any(item["severity"] == "error" for item in anomalies),
        "metric_limits": {
            "simulation_ground_truth": (
                "模擬 Run 由 Dataset configs/BS.yaml 的 targets/bistatic_targets 計算 Pd、"
                "false detections 與 range/velocity RMSE；實體 USRP 沒有標註時保持 unavailable。"
            ),
            "runtime_rd": (
                "若 frame 沒有 rd_complex，仍可由 sensing_channel_pre_mti 完整重算 RD；"
                "report 會將 runtime/offline 比較標為 unavailable。"
            ),
        },
    }
    write_json(output / "sensing_report.json", report)
    for side, node_report in node_reports.items():
        write_json(output / f"{side}_sensing_report.json", node_report)
    _write_csv(output / "sensing_frame_metrics.csv", frame_rows)
    _write_csv(output / "sensing_targets.csv", target_rows)
    _write_csv(output / "sensing_tracks.csv", tracks)
    _write_csv(output / "sensing_mti_comparison.csv", mti_comparison_rows)
    for side in node_reports:
        live_message(
            f"{side.upper()} 感測報告：{output / f'{side}_sensing_report.json'}",
            level="OK",
        )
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
        live_message(f"感測分析失敗：{exc}", level="ERROR")
        return 1
    live_message(f"感測分析完成：{output}", level="OK")
    print("Sensing", flush=True)
    if args.mode != "bistatic":
        print("├── Monostatic: BS → Target → BS", flush=True)
    if args.mode != "monostatic":
        print("└── Bistatic: BS → Target → UE", flush=True)
    bs_report = read_json_if_present(output / "bs_sensing_report.json") or {}
    ue_report = read_json_if_present(output / "ue_sensing_report.json") or {}
    print(
        "BS 端感測效能："
        f"batches={bs_report.get('processed_batches')} tracks={bs_report.get('detected_tracks')} "
        f"truth={bs_report.get('truth_metrics')}",
        flush=True,
    )
    if args.mode != "monostatic":
        print(
            "UE 端感測效能："
            f"batches={ue_report.get('processed_batches')} tracks={ue_report.get('detected_tracks')} "
            f"truth={ue_report.get('truth_metrics')}",
            flush=True,
        )
    print(
        f"  batches={report['processed_batches']} failed={report['failed_batches']} "
        f"detection_observations={report['detection_observations']} "
        f"tracks={report['detected_tracks']} plots={len(report['plots'])} "
        f"videos={len(report['videos'])}",
        flush=True,
    )
    if not report["health_ok"] and not args.allow_anomalies:
        live_message(
            f"偵測到 {len(report['anomalies'])} 項異常；報告已保留，exit code=2。",
            level="ERROR",
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
