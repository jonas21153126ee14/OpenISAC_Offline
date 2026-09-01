#!/usr/bin/env python3
"""Replay UE pre-synchronization raw IQ and compare it with runtime diagnostics."""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path
from typing import Any

_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

import numpy as np

from offline import DatasetLoader, schema
from offline_analysis_common import (
    choose_directory,
    default_output_dir,
    discover_dataset_roots,
    write_json,
)


def generate_zc_symbol(fft_size: int, cp_length: int, zc_root: int) -> np.ndarray:
    """Match generate_zc_freq()/SyncProcessor::prepare_sync_sequence()."""

    indices = np.arange(fft_size, dtype=np.float64)
    delta = fft_size & 1
    phase = -math.pi * float(zc_root) / float(fft_size) * indices * (indices + delta)
    zc_frequency = np.exp(1j * phase)
    # FFTW_BACKWARD is unnormalised; its scale cancels in the peak/average ratio.
    useful = np.fft.ifft(zc_frequency) * fft_size
    if cp_length == 0:
        return useful.astype(np.complex64)
    return np.concatenate((useful[-cp_length:], useful)).astype(np.complex64)


def replay_zc(iq: np.ndarray, fft_size: int, cp_length: int, zc_root: int) -> dict[str, Any]:
    samples = np.asarray(iq, dtype=np.complex64)
    reference = generate_zc_symbol(fft_size, cp_length, zc_root)
    symbol_length = int(reference.size)
    window_count = int(samples.size) - symbol_length + 1
    if window_count <= 0:
        return {
            "evaluated": False,
            "reason": "insufficient_samples",
            "sample_count": int(samples.size),
            "required_sample_count": symbol_length,
        }

    fft_length = 1
    while fft_length < samples.size + symbol_length - 1:
        fft_length <<= 1
    matched = np.fft.ifft(
        np.fft.fft(samples, fft_length)
        * np.fft.fft(np.conjugate(reference[::-1]), fft_length)
    )
    power = np.abs(matched[symbol_length - 1 : symbol_length - 1 + window_count]) ** 2
    max_position = int(np.argmax(power))
    peak = float(power[max_position])
    average = float(np.mean(power))
    ratio = peak / average if average > 0.0 else 0.0

    cfo_hz: float | None = None
    cfo_metric: float | None = None
    if cp_length > 0 and max_position + fft_size + cp_length <= samples.size:
        cp = samples[max_position : max_position + cp_length]
        tail = samples[max_position + fft_size : max_position + fft_size + cp_length]
        correlation = np.vdot(cp, tail)
        energy = math.sqrt(float(np.vdot(cp, cp).real) * float(np.vdot(tail, tail).real))
        cfo_metric = float(abs(correlation) / energy) if energy > 0.0 else 0.0

    return {
        "evaluated": True,
        "position_samples": max_position,
        "peak_power": peak,
        "average_power": average,
        "peak_to_average": ratio,
        "peak_to_average_db": 10.0 * math.log10(ratio) if ratio > 0.0 else None,
        "cp_phase_rad": (
            float(np.angle(correlation))
            if cp_length > 0 and max_position + fft_size + cp_length <= samples.size
            else None
        ),
        "cp_metric": cfo_metric,
        # Filled by analyze_frame after sample_rate_hz is known.
        "cp_cfo_hz": cfo_hz,
    }


def signal_metrics(iq: np.ndarray) -> dict[str, Any]:
    samples = np.asarray(iq, dtype=np.complex64)
    finite = np.isfinite(samples.real) & np.isfinite(samples.imag)
    finite_samples = samples[finite]
    if finite_samples.size == 0:
        return {
            "sample_count": int(samples.size),
            "nonfinite_samples": int(samples.size),
            "rms": None,
            "peak": None,
            "crest_factor_db": None,
            "zero_fraction": None,
            "near_full_scale_fraction": None,
        }
    magnitude = np.abs(finite_samples)
    rms = math.sqrt(float(np.mean(magnitude * magnitude)))
    peak = float(np.max(magnitude))
    return {
        "sample_count": int(samples.size),
        "nonfinite_samples": int(samples.size - finite_samples.size),
        "rms": rms,
        "peak": peak,
        "crest_factor_db": 20.0 * math.log10(peak / rms) if rms > 0.0 and peak > 0.0 else None,
        "zero_fraction": float(np.mean(magnitude == 0.0)),
        "near_full_scale_fraction": float(np.mean(magnitude >= 0.99)),
    }


def replay_secondary_sync(
    iq: np.ndarray, fft_size: int, cp_length: int, sample_rate_hz: float
) -> dict[str, Any]:
    """Match SyncProcessor::detect_sec_sync_symbol() coarse repeated-symbol scan."""

    samples = np.asarray(iq, dtype=np.complex64)
    symbol_length = fft_size + cp_length
    window_count = int(samples.size) - 2 * symbol_length + 1
    if fft_size <= 0 or window_count <= 0 or sample_rate_hz <= 0.0:
        return {"evaluated": False, "reason": "insufficient_samples"}
    a = samples[cp_length : cp_length + window_count + fft_size - 1]
    b = samples[
        symbol_length + cp_length :
        symbol_length + cp_length + window_count + fft_size - 1
    ]
    product = np.conjugate(a.astype(np.complex128)) * b.astype(np.complex128)
    energy_b = np.abs(b.astype(np.complex128)) ** 2
    product_prefix = np.concatenate((np.zeros(1, dtype=np.complex128), np.cumsum(product)))
    energy_prefix = np.concatenate((np.zeros(1, dtype=np.float64), np.cumsum(energy_b)))
    correlation = product_prefix[fft_size:] - product_prefix[:-fft_size]
    energy = energy_prefix[fft_size:] - energy_prefix[:-fft_size]
    metric = np.abs(correlation) ** 2 / np.maximum(energy * energy, 1.0e-12)
    position = int(np.argmax(metric))
    phase = float(np.angle(correlation[position]))
    return {
        "evaluated": True,
        "coarse_symbol_start": position,
        "coarse_useful_start": position + cp_length,
        "metric": float(metric[position]),
        "cfo_hz": phase * sample_rate_hz / (2.0 * math.pi * symbol_length),
    }


def replay_cfo_training(
    iq: np.ndarray,
    symbol_start: int,
    fft_size: int,
    cp_length: int,
    period_samples: int,
    sample_rate_hz: float,
) -> dict[str, Any]:
    """Match SyncProcessor::estimate_cfo_from_training_symbol()."""

    samples = np.asarray(iq, dtype=np.complex64)
    useful_start = symbol_start + cp_length
    if (
        fft_size <= 0
        or period_samples <= 0
        or period_samples >= fft_size
        or useful_start < 0
        or useful_start + fft_size > samples.size
        or sample_rate_hz <= 0.0
    ):
        return {"evaluated": False, "reason": "invalid_parameters_or_insufficient_samples"}
    first = samples[useful_start : useful_start + fft_size - period_samples].astype(
        np.complex128
    )
    second = samples[
        useful_start + period_samples : useful_start + fft_size
    ].astype(np.complex128)
    correlation = np.vdot(first, second)
    energy0 = float(np.vdot(first, first).real)
    energy1 = float(np.vdot(second, second).real)
    denominator = max(energy0 * energy1, 1.0e-12)
    metric = float(abs(correlation) ** 2 / denominator)
    phase = float(np.angle(correlation))
    return {
        "evaluated": energy0 > 0.0 and energy1 > 0.0,
        "metric": metric,
        "cfo_hz": phase * sample_rate_hz / (2.0 * math.pi * period_samples),
        "symbol_start": symbol_start,
        "period_samples": period_samples,
    }


def _integer(mapping: dict[str, Any], key: str) -> int:
    value = mapping.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"metadata field {key!r} must be an integer")
    return value


def _number(mapping: dict[str, Any], key: str) -> float:
    value = mapping.get(key)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"metadata field {key!r} must be numeric")
    return float(value)


def analyze_frame(frame: Any) -> dict[str, Any]:
    metadata = frame.metadata
    ofdm = metadata.get("ofdm", {})
    runtime = metadata.get("sync_search", {})
    stream = metadata.get("stream", {})
    identity = metadata.get("identity", {})
    fft_size = _integer(ofdm, "fft_size")
    cp_length = _integer(ofdm, "cp_length")
    sample_rate_hz = _number(ofdm, "sample_rate_hz")
    zc_root = _integer(runtime, "zc_root")

    result: dict[str, Any] = {
        "dataset_frame": str(frame.path),
        "local_capture_index": identity.get("local_capture_index"),
        "radio_time_ns": identity.get("radio_time_ns"),
        "generation": identity.get("generation"),
        "stream": stream,
        "runtime_sync_search": runtime,
        "raw_iq_present": frame.has_artifact("rx_raw_iq"),
    }
    if not result["raw_iq_present"]:
        result["classification"] = "metadata_only_stream_read"
        return result

    iq = frame.load_iq("rx_raw_iq", mmap_mode="r", required=True)
    assert iq is not None
    result["signal"] = signal_metrics(iq)
    replay = replay_zc(iq, fft_size, cp_length, zc_root)
    phase = replay.get("cp_phase_rad")
    if isinstance(phase, float):
        replay["cp_cfo_hz"] = phase * sample_rate_hz / (2.0 * math.pi * fft_size)
    result["offline_zc_replay"] = replay
    if bool(runtime.get("secondary_sync_enabled", False)):
        result["offline_secondary_sync_replay"] = replay_secondary_sync(
            iq, fft_size, cp_length, sample_rate_hz
        )
    if bool(runtime.get("cfo_training_enabled", False)) and replay.get("evaluated", False):
        period = runtime.get("cfo_training_period_samples")
        if isinstance(period, int) and not isinstance(period, bool):
            result["offline_cfo_training_replay"] = replay_cfo_training(
                iq,
                int(replay["position_samples"]) + fft_size + cp_length,
                fft_size,
                cp_length,
                period,
                sample_rate_hz,
            )

    threshold = float(runtime.get("zc_threshold_ratio", 100.0))
    replay_ratio = float(replay.get("peak_to_average", 0.0))
    runtime_evaluated = bool(runtime.get("evaluated", False))
    runtime_found = bool(runtime.get("sync_found", False))
    signal = result["signal"]
    if signal["nonfinite_samples"]:
        classification = "invalid_raw_iq"
    elif signal["near_full_scale_fraction"] is not None and signal["near_full_scale_fraction"] > 0.01:
        classification = "probable_rx_clipping"
    elif not replay.get("evaluated", False):
        classification = "insufficient_raw_iq"
    elif replay_ratio >= threshold and runtime_evaluated and not runtime_found:
        classification = "runtime_offline_detector_mismatch"
    elif replay_ratio >= threshold:
        classification = "zc_detectable_offline"
    else:
        classification = "zc_not_detectable_in_recorded_iq"
    result["classification"] = classification

    if runtime_evaluated and replay.get("evaluated", False):
        runtime_position = runtime.get("zc_position_samples")
        runtime_ratio = runtime.get("zc_peak_to_average")
        result["runtime_replay_difference"] = {
            "position_samples": (
                int(replay["position_samples"]) - int(runtime_position)
                if isinstance(runtime_position, int)
                else None
            ),
            "peak_to_average": (
                replay_ratio - float(runtime_ratio)
                if isinstance(runtime_ratio, (int, float))
                else None
            ),
            "note": (
                "Secondary-sync/CFO compensation may make runtime local-search metrics differ "
                "from the independent uncompensated global ZC replay."
            ),
        }
    return result


def analyze_bs_tx_frame(
    frame: Any,
    *,
    fft_size: int,
    cp_length: int,
    zc_root: int,
    threshold: float,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "dataset_frame": str(frame.path),
        "local_capture_index": frame.metadata.get("local_capture_index"),
        "tx_send_complete": frame.metadata.get("tx_send_complete"),
        "stream": frame.metadata.get("stream"),
        "raw_iq_present": frame.has_artifact("tx_raw_iq"),
        "reference_source": "UE pre-sync metadata; BS/UE OFDM parameters must match",
    }
    if not result["raw_iq_present"]:
        result["classification"] = "bs_tx_raw_iq_missing"
        return result
    iq = frame.load_iq("tx_raw_iq", mmap_mode="r", required=True)
    assert iq is not None
    result["signal"] = signal_metrics(iq)
    replay = replay_zc(iq, fft_size, cp_length, zc_root)
    result["offline_zc_replay"] = replay
    ratio = float(replay.get("peak_to_average", 0.0))
    result["classification"] = (
        "bs_baseband_zc_present"
        if replay.get("evaluated", False) and ratio >= threshold
        else "bs_baseband_zc_missing_or_weak"
    )
    return result


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="重建 UE 同步前 raw IQ 的 ZC/CP-CFO 指標，並與執行期同步判斷交叉比對。"
    )
    parser.add_argument("recording", nargs="?", type=Path)
    parser.add_argument("--output", type=Path, help="輸出資料夾")
    parser.add_argument("--max-batches", type=int, default=0, help="最多分析批次；0 表示全部")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    selected = args.recording.resolve() if args.recording else choose_directory("選擇同步錄製資料夾")
    output = (args.output or default_output_dir(selected, "sync")).resolve()
    if args.max_batches < 0:
        raise ValueError("--max-batches 不可小於 0")

    datasets: list[dict[str, Any]] = []
    frames: list[Any] = []
    bs_tx_frames: list[Any] = []
    integrity_errors: list[dict[str, Any]] = []
    ue_normal_events: list[dict[str, Any]] = []
    for root in discover_dataset_roots(selected):
        loader = DatasetLoader(root, validate=False)
        selected_frames = loader.list_frames(role=schema.ROLE_UE_SYNC_SEARCH_RX)
        selected_bs_frames = loader.list_frames(role=schema.ROLE_BS_DOWNLINK_TX)
        if not selected_frames and not selected_bs_frames:
            continue
        report = loader.validate()
        dataset_normal_events = [
            event for event in loader.iter_events()
            if event.get("event") == "ue_receiver_normal"
        ]
        ue_normal_events.extend(dataset_normal_events)
        integrity_errors.extend(
            {"dataset": str(root), "code": issue.code, "message": issue.message}
            for issue in report.errors
        )
        datasets.append(
            {
                "root": str(root),
                "dataset_id": loader.manifest.get("dataset_id"),
                "status": loader.manifest.get("status"),
                "ue_pre_sync_frame_count": len(selected_frames),
                "bs_tx_frame_count": len(selected_bs_frames),
                "ue_receiver_normal_event_count": len(dataset_normal_events),
                "gaps": loader.list_gaps(role=schema.ROLE_UE_SYNC_SEARCH_RX),
            }
        )
        frames.extend(selected_frames)
        bs_tx_frames.extend(selected_bs_frames)

    if not frames:
        raise RuntimeError("找不到 ue_sync_search_rx；請先啟用 capture_pre_sync_raw_iq")
    if args.max_batches:
        frames = frames[: args.max_batches]
        bs_tx_frames = bs_tx_frames[: args.max_batches]

    analyses: list[dict[str, Any]] = []
    for frame in frames:
        try:
            analyses.append(analyze_frame(frame))
        except Exception as exc:
            analyses.append(
                {
                    "dataset_frame": str(frame.path),
                    "classification": "analysis_error",
                    "error": str(exc),
                }
            )

    counts: dict[str, int] = {}
    for item in analyses:
        label = str(item.get("classification", "unknown"))
        counts[label] = counts.get(label, 0) + 1
    first_metadata = frames[0].metadata
    first_ofdm = first_metadata.get("ofdm", {})
    first_runtime = first_metadata.get("sync_search", {})
    bs_analyses: list[dict[str, Any]] = []
    for frame in bs_tx_frames:
        try:
            bs_analyses.append(
                analyze_bs_tx_frame(
                    frame,
                    fft_size=_integer(first_ofdm, "fft_size"),
                    cp_length=_integer(first_ofdm, "cp_length"),
                    zc_root=_integer(first_runtime, "zc_root"),
                    threshold=float(first_runtime.get("zc_threshold_ratio", 100.0)),
                )
            )
        except Exception as exc:
            bs_analyses.append(
                {
                    "dataset_frame": str(frame.path),
                    "classification": "analysis_error",
                    "error": str(exc),
                }
            )
    bs_counts: dict[str, int] = {}
    for item in bs_analyses:
        label = str(item.get("classification", "unknown"))
        bs_counts[label] = bs_counts.get(label, 0) + 1

    alignment_scheduled = any(
        bool(item.get("runtime_sync_search", {}).get("alignment_scheduled", False))
        for item in analyses
        if isinstance(item.get("runtime_sync_search"), dict)
    )

    if integrity_errors:
        verdict = "dataset_integrity_error"
    elif counts.get("runtime_offline_detector_mismatch", 0):
        verdict = "software_detector_mismatch_observed"
    elif alignment_scheduled and not ue_normal_events:
        verdict = "sync_detected_but_alignment_did_not_reach_normal"
    elif (
        counts.get("zc_not_detectable_in_recorded_iq", 0)
        and bs_counts.get("bs_baseband_zc_present", 0)
    ):
        verdict = "bs_baseband_ok_problem_is_after_bs_baseband_generation"
    elif bs_counts.get("bs_baseband_zc_missing_or_weak", 0):
        verdict = "bs_baseband_waveform_or_parameter_problem"
    elif counts.get("zc_detectable_offline", 0):
        verdict = "zc_is_present_in_recorded_iq"
    elif counts.get("zc_not_detectable_in_recorded_iq", 0):
        verdict = "recorded_waveform_does_not_meet_zc_threshold"
    else:
        verdict = "capture_inconclusive"

    report = {
        "analysis": "openisac_pre_sync_raw_iq",
        "recording": str(selected),
        "datasets": datasets,
        "integrity_errors": integrity_errors,
        "summary": {
            "analyzed_batches": len(analyses),
            "classification_counts": dict(sorted(counts.items())),
            "bs_tx_classification_counts": dict(sorted(bs_counts.items())),
            "ue_receiver_normal_observed": bool(ue_normal_events),
            "alignment_scheduled_observed": alignment_scheduled,
            "verdict": verdict,
            "scope": (
                "BS tx_raw_iq is pre-hardware baseband evidence. If BS baseband is good but UE IQ is "
                "weak, the remaining scope is BS RF output, cable/attenuator, tuning/gain, UE RF/ADC, "
                "or their configuration; a known-good A/B test is still required to name hardware."
            ),
        },
        "batches": analyses,
        "bs_tx_reference_frames": bs_analyses,
    }
    output.mkdir(parents=True, exist_ok=True)
    report_path = output / "sync_analysis.json"
    write_json(report_path, report)
    print(f"sync analysis: {report_path}")
    print(f"verdict: {verdict}; batches: {len(analyses)}")
    return 2 if integrity_errors or counts.get("analysis_error", 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
