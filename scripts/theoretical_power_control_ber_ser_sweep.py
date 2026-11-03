#!/usr/bin/env python3
"""Ideal-AWGN uncoded BER/SER sweep for recorded dynamic Power Control plans.

The calculation reuses the recorded BS channel profile, activated per-subcarrier
constellation/power plans, and the same Q-function approximations used by the
Phase 2 optimizer.  It intentionally excludes LDPC decoding and packet errors.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

_SCRIPT_PATH = Path(__file__).resolve()
_ROOT = Path.cwd() if _SCRIPT_PATH.name == "<stdin>" else _SCRIPT_PATH.parents[1]
for _path in (_ROOT, _ROOT / "scripts"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from offline import DatasetLoader, schema
from offline_analysis_common import discover_dataset_roots
from analyze_communication_recording import CONSTELLATION_COLORS, CONSTELLATION_POINTS


MODEL_NAME = "phase2_qam_approx_apsk_hamming_union_bound_awgn"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--snr-start", type=float, default=10.0)
    parser.add_argument("--snr-stop", type=float, default=50.0)
    parser.add_argument("--snr-step", type=float, default=1.0)
    parser.add_argument(
        "--normalization-frames-per-plan",
        type=int,
        default=8,
        help="用於估計 ChannelSimulator clean-signal normalization 的 TX frames/plan",
    )
    parser.add_argument("--plan-id", type=int, action="append")
    parser.add_argument("--no-plot", action="store_true")
    return parser.parse_args(argv)


def _snr_points(start: float, stop: float, step: float) -> np.ndarray:
    if not all(math.isfinite(value) for value in (start, stop, step)):
        raise ValueError("SNR range must be finite")
    if step <= 0.0 or stop < start:
        raise ValueError("SNR range requires stop >= start and step > 0")
    count = int(math.floor((stop - start) / step + 1.0e-12)) + 1
    values = start + np.arange(count, dtype=np.float64) * step
    if values[-1] < stop - 1.0e-9:
        values = np.append(values, stop)
    return values


def _load_bs_dataset(recording: Path) -> tuple[Path, dict[str, Any], list[Any]]:
    import yaml

    for root in discover_dataset_roots(recording):
        loader = DatasetLoader(root, validate=False)
        frames = loader.list_frames(role=schema.ROLE_BS_DOWNLINK_TX)
        config_path = root / "configs" / "BS.yaml"
        if frames and config_path.is_file():
            config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
            if not isinstance(config, dict):
                raise ValueError(f"invalid BS YAML: {config_path}")
            return root, config, frames
    raise FileNotFoundError(f"no BS downlink Dataset with configs/BS.yaml under {recording}")


def _has_user_payload(frame: Any) -> bool:
    packets = frame.metadata.get("tx_packets", [])
    return isinstance(packets, list) and any(
        isinstance(packet, dict)
        and schema.is_user_payload_packet_flags(packet.get("flags"))
        for packet in packets
    )


def _channel_power_gain(config: dict[str, Any], fft_size: int) -> np.ndarray:
    simulation = config.get("simulation", {})
    taps = simulation.get("comm_multipath_taps") if isinstance(simulation, dict) else None
    if not isinstance(taps, list) or not taps:
        raise ValueError("BS.yaml simulation.comm_multipath_taps is empty")
    subcarriers = np.arange(fft_size, dtype=np.float64)
    response = np.zeros(fft_size, dtype=np.complex128)
    for tap in taps:
        if not isinstance(tap, dict):
            raise ValueError("invalid communication tap")
        delay = int(tap["delay_samples"])
        magnitude = 10.0 ** (float(tap["gain_db"]) / 20.0)
        phase = math.radians(float(tap.get("phase_deg", 0.0)))
        coefficient = magnitude * complex(math.cos(phase), math.sin(phase))
        response += coefficient * np.exp(
            -2.0j * math.pi * subcarriers * delay / fft_size
        )
    gain = np.abs(response) ** 2
    if not np.all(np.isfinite(gain)) or not np.any(gain > 0.0):
        raise ValueError("communication channel response is invalid")
    return gain


def _bits_by_name() -> dict[str, int]:
    return {
        name: int(schema.CONSTELLATION_BITS_PER_SYMBOL[constellation_id])
        for constellation_id, name in schema.CONSTELLATION_NAMES.items()
    }


@lru_cache(maxsize=16)
def _pairwise_parameters(name: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    points = np.asarray(CONSTELLATION_POINTS[name], dtype=np.complex128)
    i, j = np.triu_indices(len(points), 1)
    distances = np.abs(points[i] - points[j]) ** 2
    # Round down only: merging near-identical distances cannot weaken the bound.
    distance, groups = np.unique(np.floor(distances * 1e12) / 1e12, return_inverse=True)
    hamming = np.array([int(a ^ b).bit_count() for a, b in zip(i, j)])
    ber_weight = np.bincount(groups, weights=hamming) * 2 / (len(points) * _bits_by_name()[name])
    ser_weight = np.bincount(groups) * 2 / len(points)
    return distance, ber_weight, ser_weight


def _q_function(values: np.ndarray) -> np.ndarray:
    flat = np.asarray(values, dtype=np.float64).reshape(-1)
    result = np.fromiter(
        (0.5 * math.erfc(float(value) / math.sqrt(2.0)) for value in flat),
        dtype=np.float64,
        count=flat.size,
    )
    return result.reshape(np.asarray(values).shape)


def constellation_error_rates(
    name: str, symbol_snr_linear: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Return QAM approximations or APSK all-pair AWGN BER/SER upper bounds."""
    gamma = np.maximum(np.asarray(symbol_snr_linear, dtype=np.float64), 0.0)
    bits = _bits_by_name()[name]
    point_count = int(CONSTELLATION_POINTS[name].size)
    if name == "QPSK":
        q = _q_function(np.sqrt(gamma))
        ber = q
        ser = 2.0 * q - q * q
    elif name.endswith("QAM"):
        q = _q_function(np.sqrt(3.0 * gamma / (point_count - 1.0)))
        axis = 2.0 * (1.0 - 1.0 / math.sqrt(point_count)) * q
        ber = (2.0 / bits) * axis
        ser = 1.0 - (1.0 - axis) ** 2
    else:
        distances, bit_weights, symbol_weights = _pairwise_parameters(name)
        ber = np.zeros_like(gamma); ser = np.zeros_like(gamma)
        for distance, bit_weight, symbol_weight in zip(distances, bit_weights, symbol_weights):
            q = _q_function(np.sqrt(distance * gamma / 2.0))
            ber += bit_weight * q
            ser += symbol_weight * q
    return np.clip(ber, 0.0, 1.0), np.clip(ser, 0.0, 1.0)


def _uniform_sample(items: list[Any], count: int) -> list[Any]:
    if count >= len(items):
        return items
    positions = np.rint(np.linspace(0, len(items) - 1, count)).astype(np.int64)
    return [items[int(position)] for position in positions]


def _recorded_plans(
    frames: list[Any],
    fft_size: int,
    channel_gain: np.ndarray,
    *,
    normalization_frames_per_plan: int,
    selected_plan_ids: set[int] | None,
) -> list[dict[str, Any]]:
    groups: dict[int, list[Any]] = defaultdict(list)
    for frame in frames:
        if not _has_user_payload(frame):
            continue
        plan = frame.metadata.get("power_control")
        if not isinstance(plan, dict):
            continue
        plan_id = plan.get("plan_id")
        if not isinstance(plan_id, int):
            continue
        if selected_plan_ids is not None and plan_id not in selected_plan_ids:
            continue
        groups[plan_id].append(frame)
    if not groups:
        raise ValueError("no activated Power Control payload frames found")

    result: list[dict[str, Any]] = []
    for plan_id, plan_frames in sorted(groups.items()):
        plan = plan_frames[0].metadata["power_control"]
        names = np.asarray(plan.get("constellation_names", []), dtype=object)
        powers = np.asarray(plan.get("power_linear", []), dtype=np.float64)
        if names.size != fft_size or powers.size != fft_size:
            raise ValueError(f"plan {plan_id} allocation length does not equal fft_size")
        if np.any(powers <= 0.0) or not np.all(np.isfinite(powers)):
            raise ValueError(f"plan {plan_id} has invalid power")
        unknown = sorted(set(str(name) for name in names) - set(CONSTELLATION_POINTS))
        if unknown:
            raise ValueError(f"plan {plan_id} has unknown constellations: {unknown}")

        sampled = _uniform_sample(
            plan_frames, max(1, normalization_frames_per_plan)
        )
        payload_counts = np.zeros(fft_size, dtype=np.float64)
        clean_power_samples: list[float] = []
        for frame in sampled:
            grid = np.asarray(frame.load_npy(
                "tx_symbol_grid", mmap_mode=None, required=True
            ))
            resource = np.asarray(frame.load_npy(
                "tx_resource_type", mmap_mode=None, required=True
            ))
            if grid.shape != resource.shape or grid.shape[0] != fft_size:
                raise ValueError(f"plan {plan_id} representative grid shape mismatch")
            finite = np.isfinite(grid.real) & np.isfinite(grid.imag)
            payload = (
                finite
                & (resource == schema.RESOURCE_TYPE_PAYLOAD)
                & (np.abs(grid) > 1.0e-8)
            )
            payload_counts += np.count_nonzero(payload, axis=1)
            energy_by_subcarrier = np.mean(
                np.where(finite, np.abs(grid) ** 2, 0.0), axis=1
            )
            clean_power_samples.append(float(np.mean(
                energy_by_subcarrier * channel_gain
            )))
        clean_power = float(np.mean(clean_power_samples))
        if not math.isfinite(clean_power) or clean_power <= 0.0:
            raise ValueError(f"plan {plan_id} clean received power is invalid")
        result.append(
            {
                "plan_id": plan_id,
                "recorded_payload_frames": len(plan_frames),
                "normalization_frames": len(sampled),
                "constellation_names": names,
                "power_linear": powers,
                "payload_re_counts": payload_counts,
                "clean_received_power_before_snr_scaling": clean_power,
            }
        )
    return result


def analyze(
    recording: Path,
    output: Path,
    *,
    snr_start: float,
    snr_stop: float,
    snr_step: float,
    normalization_frames_per_plan: int,
    selected_plan_ids: set[int] | None,
    plots: bool,
) -> dict[str, Any]:
    dataset_root, config, frames = _load_bs_dataset(recording)
    ofdm = config.get("ofdm_frame", {})
    fft_size = int(ofdm.get("fft_size", 0)) if isinstance(ofdm, dict) else 0
    if fft_size <= 0:
        raise ValueError("BS.yaml ofdm_frame.fft_size is invalid")
    channel_gain = _channel_power_gain(config, fft_size)
    plans = _recorded_plans(
        frames,
        fft_size,
        channel_gain,
        normalization_frames_per_plan=max(1, normalization_frames_per_plan),
        selected_plan_ids=selected_plan_ids,
    )
    bits_by_name = _bits_by_name()
    rows: list[dict[str, Any]] = []
    per_plan_rows: list[dict[str, Any]] = []
    for snr_db in _snr_points(snr_start, snr_stop, snr_step):
        target_snr = 10.0 ** (float(snr_db) / 10.0)
        bit_errors = bit_count = symbol_errors = symbol_count = 0.0
        for plan in plans:
            names = plan["constellation_names"]
            powers = plan["power_linear"]
            counts = plan["payload_re_counts"]
            gamma = (
                target_snr * powers * channel_gain
                / plan["clean_received_power_before_snr_scaling"]
            )
            plan_bit_errors = plan_bits = plan_symbol_errors = plan_symbols = 0.0
            for raw_name in np.unique(names):
                name = str(raw_name)
                selected = names == raw_name
                ber, ser = constellation_error_rates(name, gamma[selected])
                symbol_weights = counts[selected]
                bit_weights = symbol_weights * bits_by_name[name]
                plan_bit_errors += float(np.sum(ber * bit_weights))
                plan_bits += float(np.sum(bit_weights))
                plan_symbol_errors += float(np.sum(ser * symbol_weights))
                plan_symbols += float(np.sum(symbol_weights))
            scale = (
                plan["recorded_payload_frames"]
                / max(1, plan["normalization_frames"])
            )
            bit_errors += plan_bit_errors * scale
            bit_count += plan_bits * scale
            symbol_errors += plan_symbol_errors * scale
            symbol_count += plan_symbols * scale
            per_plan_rows.append(
                {
                    "snr_db": float(snr_db),
                    "plan_id": int(plan["plan_id"]),
                    "uncoded_ber": plan_bit_errors / plan_bits,
                    "ser": plan_symbol_errors / plan_symbols,
                }
            )
        rows.append(
            {
                "snr_db": float(snr_db),
                "uncoded_ber": bit_errors / bit_count,
                "ser": symbol_errors / symbol_count,
            }
        )

    output.mkdir(parents=True, exist_ok=True)
    csv_path = output / "theoretical_uncoded_ber_ser_sweep.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    simulation = config.get("simulation", {})
    power_control = config.get("power_control", {})
    report = {
        "analysis": "OpenISAC ideal-AWGN theoretical uncoded BER/SER sweep",
        "model": MODEL_NAME,
        "recording": str(recording.resolve()),
        "dataset_root": str(dataset_root),
        "output_dir": str(output.resolve()),
        "inputs": {
            "fft_size": fft_size,
            "recorded_target_snr_db": simulation.get("target_snr_db"),
            "optimizer_ber_threshold": power_control.get("optimizer_ber_threshold"),
            "optimizer_communication_noise": power_control.get(
                "optimizer_communication_noise"
            ),
            "selected_plan_ids": [int(plan["plan_id"]) for plan in plans],
            "recorded_payload_frames": sum(
                int(plan["recorded_payload_frames"]) for plan in plans
            ),
        },
        "assumptions": [
            "perfect synchronization and channel knowledge",
            "complex AWGN after the recorded frequency-selective channel",
            "ChannelSimulator target SNR normalizes aggregate clean received power",
            "recorded activated plans are reused because target_snr_db is not an optimizer input",
            "QAM BER is approximate; APSK uses the Hamming-weighted all-pair bound behind the Phase2 lookup table",
            "LDPC decoding, payload BER, BLER, and PER are intentionally excluded",
        ],
        "plans": [
            {
                "plan_id": int(plan["plan_id"]),
                "recorded_payload_frames": int(plan["recorded_payload_frames"]),
                "normalization_frames": int(plan["normalization_frames"]),
                "clean_received_power_before_snr_scaling": float(
                    plan["clean_received_power_before_snr_scaling"]
                ),
                "constellation_counts": {
                    name: int(np.count_nonzero(plan["constellation_names"] == name))
                    for name in sorted(set(str(value) for value in plan["constellation_names"]))
                },
                "power_minimum": float(np.min(plan["power_linear"])),
                "power_mean": float(np.mean(plan["power_linear"])),
                "power_maximum": float(np.max(plan["power_linear"])),
            }
            for plan in plans
        ],
        "sweep": rows,
        "per_plan_sweep": per_plan_rows,
        "outputs": {"csv": str(csv_path)},
    }

    if plots:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        figure, axis = plt.subplots(figsize=(8.5, 5.2), constrained_layout=True)
        snr = np.asarray([row["snr_db"] for row in rows])
        ber = np.maximum(np.asarray([row["uncoded_ber"] for row in rows]), 1.0e-15)
        ser = np.maximum(np.asarray([row["ser"] for row in rows]), 1.0e-15)
        axis.semilogy(snr, ber, marker="o", markersize=3, label="Uncoded BER")
        axis.semilogy(snr, ser, marker="s", markersize=3, label="SER")
        axis.set_xlabel("ChannelSimulator target SNR (dB)")
        axis.set_ylabel("Theoretical error rate")
        axis.set_title("Dynamic Power Control: ideal-AWGN BER/SER theory")
        axis.grid(True, which="both", alpha=0.3)
        axis.legend()
        plot_path = output / "theoretical_uncoded_ber_ser_sweep.png"
        figure.savefig(plot_path, dpi=180)
        plt.close(figure)
        report["outputs"]["plot"] = str(plot_path)

    json_path = output / "theoretical_uncoded_ber_ser_sweep.json"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote {csv_path}")
    print(f"wrote {json_path}")
    if "plot" in report["outputs"]:
        print(f"wrote {report['outputs']['plot']}")
    return report


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    recording = args.recording.expanduser().resolve()
    output = (
        args.output.expanduser().resolve()
        if args.output is not None
        else recording / "analysis" / "theoretical_communication"
    )
    report = analyze(
        recording,
        output,
        snr_start=args.snr_start,
        snr_stop=args.snr_stop,
        snr_step=args.snr_step,
        normalization_frames_per_plan=args.normalization_frames_per_plan,
        selected_plan_ids=None if args.plan_id is None else set(args.plan_id),
        plots=not args.no_plot,
    )
    for row in report["sweep"]:
        if abs(float(row["snr_db"]) - 22.0) <= 1.0e-9:
            print(
                f"SNR=22 dB theory: uncoded_BER={row['uncoded_ber']:.8g} "
                f"SER={row['ser']:.8g}"
            )
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
