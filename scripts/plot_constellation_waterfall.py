#!/usr/bin/env python3
"""Per-constellation EVM / SER waterfall curves vs target SNR.
Per-constellation coded/information BER is NOT computed: the coded-bit stream
is scrambled and interleaved across the whole frame before per-subcarrier
modulation, and the recorded artifacts expose no subcarrier -> coded-bit map.

Usage:
    python3 scripts/plot_constellation_waterfall.py \\
        build/data/manual_pc_mixed7_r10:20 \\
        build/data/manual_pc_mixed7_r11:40 \\
        --output build/data/mixed7_waterfall

Each positional argument is DATASET_DIR or DATASET_DIR:SNR_DB. Without the
suffix, target SNR is read from that capture's configs/BS.yaml.
"""

from __future__ import annotations

import argparse
import csv
import math
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

_SCRIPTS_DIR = Path(__file__).resolve().parent
_ROOT = _SCRIPTS_DIR.parent
for _path in (_ROOT, _SCRIPTS_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from offline import DatasetLoader, error_vector_magnitude, schema, symbol_error_rate
from offline_analysis_common import discover_dataset_roots
import analyze_communication_recording as acr
COLORS = {
    "QPSK": "#2a78d6",
    "8APSK": "#eb6834",
    "16APSK": "#1baf7a",
    "16QAM": "#eda100",
    "32APSK": "#e87ba4",
    "64QAM": "#008300",
    "256QAM": "#4a3aa7",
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
CONSTELLATION_ORDER = list(COLORS)
SNR_RE = re.compile(r"target_snr_db:\s*([-\d.]+)")

_CONTROL_RE_STATS: dict[str, int] = {"dropped": 0, "total": 0}
_NEAREST_NEIGHBOR_WORKING_SET_BYTES = 64 * 1024 * 1024


def _gray_to_binary(gray: int) -> int:
    value = gray
    while True:
        gray >>= 1
        if gray == 0:
            break
        value ^= gray
    return value


def _finish(symbols: np.ndarray) -> np.ndarray:
    symbols = symbols - symbols.mean()
    average_energy = float(np.mean(np.abs(symbols) ** 2))
    if not (average_energy > 0.0) or not np.isfinite(average_energy):
        raise ValueError("constellation has invalid average energy")
    return symbols / np.sqrt(average_energy)


def _square_qam(bits_per_symbol: int) -> np.ndarray:
    axis_bits = bits_per_symbol // 2
    side = 1 << axis_bits
    mask = side - 1
    out = np.empty(1 << bits_per_symbol, dtype=complex)
    for label in range(out.size):
        i_level = (side - 1) - 2 * _gray_to_binary((label >> axis_bits) & mask)
        q_level = (side - 1) - 2 * _gray_to_binary(label & mask)
        out[label] = complex(i_level, q_level)
    return _finish(out)


def _apsk(bits_per_symbol: int, points_per_ring: list[int], radii: list[float]) -> np.ndarray:
    symbols: list[complex] = []
    for ring, radius in enumerate(radii):
        count = points_per_ring[ring]
        phase_offset = 0.0 if (ring % 2) == 0 else np.pi / count
        for index in range(count):
            phase = 2.0 * np.pi * index / count + phase_offset
            symbols.append(complex(radius * np.cos(phase), radius * np.sin(phase)))
    if len(symbols) != (1 << bits_per_symbol):
        raise ValueError("APSK ring population does not match bit width")
    return _finish(np.asarray(symbols, dtype=complex))


# Single source of truth for offline TX/RX reference points.
CONSTELLATION_POINTS: dict[str, np.ndarray] = acr.CONSTELLATION_POINTS


def _is_on_alphabet(
    tx: np.ndarray,
    names: np.ndarray,
    powers: np.ndarray,
    subcarriers: np.ndarray,
    rtol: float = 1.0e-3,
) -> np.ndarray:
    """True where the TX symbol lies on its subcarrier's planned alphabet.

    Known limit: a block that is both QPSK and power_linear == 1.0 is
    indistinguishable from a control RE. Mixed7 has no such block.
    """
    keep = np.zeros(tx.shape, dtype=bool)
    element_names = names[subcarriers]
    for raw_name in np.unique(element_names):
        name = str(raw_name)
        if name not in CONSTELLATION_POINTS:
            continue
        group = element_names == name
        if not np.any(group):
            continue
        group_tx = tx[group]
        group_powers = powers[subcarriers[group]]
        for power in np.unique(group_powers):
            sub = group_powers == power
            alphabet = CONSTELLATION_POINTS[name] * np.sqrt(float(power))
            if alphabet.size < 2:
                continue
            spacing = np.min(
                np.abs(alphabet[:, None] - alphabet[None, :]) + np.eye(alphabet.size) * 1.0e9
            )
            distance = np.min(np.abs(group_tx[sub][:, None] - alphabet[None, :]), axis=1)
            keep[np.flatnonzero(group)[sub]] = distance <= rtol * spacing
    return keep


def _parse_point_arg(raw: str) -> tuple[Path, float | None]:
    if ":" in raw:
        maybe_path, _, maybe_snr = raw.rpartition(":")
        try:
            return Path(maybe_path), float(maybe_snr)
        except ValueError:
            pass
    return Path(raw), None


def _snr_from_config(dataset_dir: Path) -> float | None:
    for config in sorted(dataset_dir.rglob("configs/BS.yaml")):
        match = SNR_RE.search(config.read_text(encoding="utf-8"))
        if match:
            return float(match.group(1))
    return None


def _activated_plan(loaders: list[DatasetLoader]) -> dict[str, Any] | None:
    plan = None
    for loader in loaders:
        for frame in loader.list_frames(role=schema.ROLE_BS_DOWNLINK_TX):
            if frame.metadata.get("power_control"):
                plan = frame.metadata["power_control"]
    return plan


def _payload_symbols_by_subcarrier(
    tx_frame: Any, rx_frame: Any, plan: dict[str, Any] | None = None
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Payload resource elements plus the native subcarrier index of each.

    With `plan`, drops REs whose TX symbol is off the plan's alphabet. Those
    are the 128 control REs at the head of every LDPC packet (marker +
    mini-header), which BS.cpp emits as unit-power QPSK regardless of the
    plan, and which tx_resource_type cannot distinguish from payload. Left in,
    they bias per-constellation EVM and put spurious QPSK blobs in the
    higher-order scatter panels. plan=None keeps the original behaviour.
    """
    tx_grid = np.asarray(tx_frame.load_npy("tx_symbol_grid", mmap_mode=None, required=True))
    resource = np.asarray(tx_frame.load_npy("tx_resource_type", mmap_mode=None, required=True))
    rx_grid = np.asarray(rx_frame.load_npy("rx_equalized_grid", mmap_mode=None, required=True))
    if tx_grid.shape != resource.shape or tx_grid.shape != rx_grid.shape:
        raise ValueError(
            f"TX/RX grid shape mismatch: tx={tx_grid.shape}, map={resource.shape}, rx={rx_grid.shape}"
        )
    mask = (
        (resource == 1)
        & np.isfinite(tx_grid.real)
        & np.isfinite(tx_grid.imag)
        & np.isfinite(rx_grid.real)
        & np.isfinite(rx_grid.imag)
        & (np.abs(tx_grid) > 1.0e-8)
    )
    if not np.any(mask):
        return np.array([], dtype=complex), np.array([], dtype=complex), np.array([], dtype=int)
    # Grid is (subcarrier, symbol): broadcast down axis 0, never shape[-1].
    subcarrier_index = np.broadcast_to(np.arange(tx_grid.shape[0])[:, None], tx_grid.shape)
    tx_sel, rx_sel, sub_sel = tx_grid[mask], rx_grid[mask], subcarrier_index[mask]

    if plan is not None:
        names = np.asarray(plan["constellation_names"], dtype=object)
        powers = np.asarray(plan.get("power_linear", []), dtype=float)
        if powers.size == names.size and names.size > 0 and int(sub_sel.max()) < names.size:
            keep = _is_on_alphabet(tx_sel, names, powers, sub_sel)
            _CONTROL_RE_STATS["dropped"] += int(np.sum(~keep))
            _CONTROL_RE_STATS["total"] += int(keep.size)
            tx_sel, rx_sel, sub_sel = tx_sel[keep], rx_sel[keep], sub_sel[keep]
    return tx_sel, rx_sel, sub_sel


def _nearest_neighbor_labels(reference: np.ndarray, received: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    rounded_reference = np.round(reference, decimals=8)
    alphabet, ref_labels = np.unique(rounded_reference, return_inverse=True)
    decided_labels = np.empty(received.size, dtype=np.intp)
    if received.size == 0 or alphabet.size == 0:
        return ref_labels, decided_labels

    # A full N-by-M distance matrix is prohibitively large for long captures
    # (for example, 10 million 256QAM REs require about 19 GiB).  Process RX
    # points in bounded chunks while preserving the exact nearest-neighbour
    # decision used by the original vectorized implementation.
    complex_bytes = np.dtype(np.result_type(received.dtype, alphabet.dtype)).itemsize
    distance_bytes = received.real.dtype.itemsize
    bytes_per_row = max(1, alphabet.size * (complex_bytes + distance_bytes))
    chunk_rows = max(1, _NEAREST_NEIGHBOR_WORKING_SET_BYTES // bytes_per_row)
    for start in range(0, received.size, chunk_rows):
        stop = min(received.size, start + chunk_rows)
        distances = np.abs(received[start:stop, None] - alphabet[None, :])
        decided_labels[start:stop] = np.argmin(distances, axis=1)
    return ref_labels, decided_labels


def _collect_point(dataset_dir: Path, snr_override: float | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    roots = discover_dataset_roots(dataset_dir)
    if not roots:
        raise RuntimeError(f"no dataset.json found under {dataset_dir}")
    loaders = [DatasetLoader(root, validate=False) for root in roots]

    plan = _activated_plan(loaders)
    if plan is None:
        raise RuntimeError(f"no activated power_control plan in {dataset_dir}")
    names = np.asarray(plan["constellation_names"], dtype=object)

    tx_frames = [f for loader in loaders for f in loader.list_frames(role=schema.ROLE_BS_DOWNLINK_TX)]
    rx_frames = [f for loader in loaders for f in loader.list_frames(role=schema.ROLE_UE_DOWNLINK_RX)]
    matches = acr._match_by_packet_sequence(tx_frames, rx_frames)
    if not matches:
        raise RuntimeError(f"no ground-truth-matched downlink frames in {dataset_dir}")

    ref_points: dict[str, list[np.ndarray]] = defaultdict(list)
    rx_points: dict[str, list[np.ndarray]] = defaultdict(list)

    for tx, rx in matches:
        ref, received, subcarriers = _payload_symbols_by_subcarrier(tx, rx, plan)
        if ref.size == 0:
            continue
        if int(subcarriers.max()) >= names.size:
            raise RuntimeError(
                f"{dataset_dir}: grid subcarrier index {int(subcarriers.max())} "
                f"exceeds plan's {names.size} named subcarriers"
            )
        labels = names[subcarriers]
        for constellation in CONSTELLATION_ORDER:
            group = labels == constellation
            if not np.any(group):
                continue
            ref_points[constellation].append(ref[group])
            rx_points[constellation].append(received[group])

    snr_db = snr_override if snr_override is not None else _snr_from_config(dataset_dir)
    if snr_db is None:
        raise RuntimeError(f"could not determine target_snr_db for {dataset_dir}; pass DIR:SNR explicitly")

    rows: list[dict[str, Any]] = []
    for constellation in CONSTELLATION_ORDER:
        if constellation not in ref_points:
            continue
        ref_all = np.concatenate(ref_points[constellation])
        rx_all = np.concatenate(rx_points[constellation])
        evm = error_vector_magnitude(ref_all, rx_all)
        ref_labels, decided_labels = _nearest_neighbor_labels(ref_all, rx_all)
        ser_result = symbol_error_rate(ref_labels, decided_labels)
        rows.append(
            {
                "dataset": str(dataset_dir),
                "snr_db": float(snr_db),
                "constellation": constellation,
                "resource_elements": int(ref_all.size),
                "evm_db": evm.evm_db,
                "ser": ser_result.rate,
                "symbol_errors": ser_result.numerator,
                "symbols": ser_result.denominator,
            }
        )
    if not rows:
        raise RuntimeError(f"no payload REs matched any known constellation in {dataset_dir}")

    plan_fingerprint = {
        "constellation_names": list(map(str, names)),
        "power_linear": np.asarray(plan.get("power_linear", []), dtype=float),
    }
    return rows, plan_fingerprint


def _plans_match(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return _plan_diff_reason(a, b) is None


def _plan_diff_reason(a: dict[str, Any], b: dict[str, Any]) -> str | None:
    """Names must match exactly; power only within tolerance, since recorded
    power_linear carries harmless float noise run-to-run."""
    names_a, names_b = a["constellation_names"], b["constellation_names"]
    if len(names_a) != len(names_b):
        return f"constellation_names length differs ({len(names_a)} vs {len(names_b)})"
    mismatches = [i for i, (x, y) in enumerate(zip(names_a, names_b)) if x != y]
    if mismatches:
        sample = mismatches[:5]
        detail = ", ".join(f"subcarrier {i}: {names_a[i]!r} vs {names_b[i]!r}" for i in sample)
        return f"constellation_names differ at {len(mismatches)} subcarrier(s) (e.g. {detail})"
    power_a, power_b = a["power_linear"], b["power_linear"]
    if power_a.shape != power_b.shape:
        return f"power_linear length differs ({power_a.size} vs {power_b.size})"
    if not np.allclose(power_a, power_b, rtol=1.0e-6, atol=1.0e-9):
        max_diff = float(np.max(np.abs(power_a - power_b))) if power_a.size else 0.0
        worst = int(np.argmax(np.abs(power_a - power_b))) if power_a.size else -1
        return (
            f"power_linear differs by up to {max_diff:.6g} (worst at subcarrier {worst}: "
            f"{power_a[worst]:.6g} vs {power_b[worst]:.6g})"
        )
    return None


def _plot(rows: list[dict[str, Any]], output: Path) -> None:
    fig, (evm_axis, ser_axis) = plt.subplots(1, 2, figsize=(13, 5), constrained_layout=True)
    for constellation in CONSTELLATION_ORDER:
        selected = sorted(
            (row for row in rows if row["constellation"] == constellation), key=lambda row: row["snr_db"]
        )
        if not selected:
            continue
        x = [row["snr_db"] for row in selected]
        evm_axis.plot(
            x, [row["evm_db"] for row in selected], marker="o", color=COLORS[constellation], label=constellation
        )
        ser_axis.plot(
            x,
            [max(row["ser"], 1.0e-8) for row in selected],
            marker="o",
            color=COLORS[constellation],
            label=constellation,
        )
    evm_axis.set(title="EVM vs target SNR", xlabel="Target SNR (dB)", ylabel="EVM (dB)")
    evm_axis.grid(True, alpha=0.3)
    ser_axis.set(title="Symbol error rate vs target SNR", xlabel="Target SNR (dB)", ylabel="SER")
    ser_axis.set_yscale("log")
    ser_axis.grid(True, which="both", alpha=0.3)
    ser_axis.legend(fontsize=8, ncol=2)
    fig.suptitle("Per-constellation (ground-truth EVM / nearest-neighbor SER)")
    fig.savefig(output / "constellation_waterfall.png", dpi=180)
    plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("points", nargs="+", help="DATASET_DIR or DATASET_DIR:SNR_DB, one per capture")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--constellation",
        nargs="+",
        choices=CONSTELLATION_ORDER,
        metavar="NAME",
        help=f"Only plot these (default: all present). Choices: {', '.join(CONSTELLATION_ORDER)}",
    )
    parser.add_argument(
        "--snr",
        nargs="+",
        type=float,
        metavar="DB",
        help="Only keep points at these target SNRs, e.g. --snr 20 40",
    )
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    all_rows: list[dict[str, Any]] = []
    reference_plan: dict[str, Any] | None = None
    for raw_point in args.points:
        dataset_dir, snr_override = _parse_point_arg(raw_point)
        rows, plan_fingerprint = _collect_point(dataset_dir, snr_override)
        if reference_plan is None:
            reference_plan = plan_fingerprint
        else:
            reason = _plan_diff_reason(plan_fingerprint, reference_plan)
            if reason:
                print(
                    f"warning: {dataset_dir} used a different power_control plan than the first "
                    f"point supplied ({reason}) -- EVM/SER differences may reflect the plan change, "
                    "not SNR alone",
                    file=sys.stderr,
                )
        all_rows.extend(rows)
        print(f"{dataset_dir}: snr={rows[0]['snr_db']}dB, {len(rows)} constellations recovered")

    dropped, total = _CONTROL_RE_STATS["dropped"], _CONTROL_RE_STATS["total"]
    if total:
        print(
            f"control-symbol filter: dropped {dropped:,} of {total:,} payload-region RE "
            f"({100.0 * dropped / total:.1f}%)"
        )

    if args.constellation:
        before = len(all_rows)
        all_rows = [row for row in all_rows if row["constellation"] in args.constellation]
        print(f"constellation filter: kept {len(all_rows)} of {before} rows")
    if args.snr:
        wanted = [float(value) for value in args.snr]
        before = len(all_rows)
        all_rows = [row for row in all_rows if any(math.isclose(row["snr_db"], v) for v in wanted)]
        print(f"SNR filter: kept {len(all_rows)} of {before} rows")
    if not all_rows:
        raise SystemExit("no rows left after --constellation/--snr filtering")

    fieldnames = ["dataset", "snr_db", "constellation", "resource_elements", "evm_db", "ser", "symbol_errors", "symbols"]
    with (args.output / "constellation_waterfall.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(all_rows)

    _plot(all_rows, args.output)
    print(f"wrote {args.output / 'constellation_waterfall.png'} and constellation_waterfall.csv ({len(all_rows)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
