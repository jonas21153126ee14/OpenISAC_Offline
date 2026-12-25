#!/usr/bin/env python3
"""Post-equalizer IQ constellation scatter for both directions, one capture.

Companion to plot_constellation_waterfall.py, reusing its subcarrier
extraction and control-symbol filter. Writes two figures:

  * constellation_scatter.png         -- both receive chains side by side,
                                         all constellations overlaid
  * constellation_scatter_by_type.png -- one panel per constellation, each on
                                         its own axes

Uplink payload is always QPSK; power control only touches downlink payload
REs, so the uplink panel is a single QPSK series for sanity-checking.

Usage:
    python3 scripts/plot_constellation_iq.py build/data/RUN_ID \\
        --output build/data/RUN_ID/analysis/scatter
"""

from __future__ import annotations

import argparse
import sys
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

from offline import DatasetLoader, schema
from offline_analysis_common import discover_dataset_roots
import analyze_communication_recording as acr
import plot_constellation_waterfall as pcw

COLORS = pcw.COLORS
CONSTELLATION_ORDER = pcw.CONSTELLATION_ORDER


def _collect_downlink(dataset_dir: Path) -> tuple[dict[str, list[np.ndarray]] | None, int]:
    roots = discover_dataset_roots(dataset_dir)
    loaders = [DatasetLoader(root, validate=False) for root in roots]
    plan = pcw._activated_plan(loaders)
    if plan is None:
        return None, 0
    names = np.asarray(plan["constellation_names"], dtype=object)

    tx_frames = [f for loader in loaders for f in loader.list_frames(role=schema.ROLE_BS_DOWNLINK_TX)]
    rx_frames = [f for loader in loaders for f in loader.list_frames(role=schema.ROLE_UE_DOWNLINK_RX)]
    matches = acr._match_by_packet_sequence(tx_frames, rx_frames)
    if not matches:
        return None, 0

    by_constellation: dict[str, list[np.ndarray]] = {}
    for tx, rx in matches:
        ref, received, subcarriers = pcw._payload_symbols_by_subcarrier(tx, rx, plan)
        if ref.size == 0:
            continue
        labels = names[subcarriers]
        for name in CONSTELLATION_ORDER:
            mask = labels == name
            if not np.any(mask):
                continue
            entry = by_constellation.setdefault(
                name, [np.array([], dtype=complex), np.array([], dtype=complex)]
            )
            entry[0] = np.concatenate([entry[0], ref[mask]])
            entry[1] = np.concatenate([entry[1], received[mask]])
    return (by_constellation or None), len(matches)


def _collect_uplink(dataset_dir: Path) -> tuple[dict[str, list[np.ndarray]] | None, int]:
    roots = discover_dataset_roots(dataset_dir)
    loaders = [DatasetLoader(root, validate=False) for root in roots]
    tx_frames = [f for loader in loaders for f in loader.list_frames(role=schema.ROLE_UE_UPLINK_TX)]
    rx_frames = [f for loader in loaders for f in loader.list_frames(role=schema.ROLE_BS_UPLINK_RX)]
    matches = acr._match_by_packet_sequence(tx_frames, rx_frames)
    if not matches:
        return None, 0

    ref_all: list[np.ndarray] = []
    rx_all: list[np.ndarray] = []
    for tx, rx in matches:
        ref, received, _ = pcw._payload_symbols_by_subcarrier(tx, rx)
        if ref.size == 0:
            continue
        ref_all.append(ref)
        rx_all.append(received)
    if not ref_all:
        return None, 0
    return {"QPSK": [np.concatenate(ref_all), np.concatenate(rx_all)]}, len(matches)


def _select(
    by_constellation: dict[str, list[np.ndarray]] | None, chosen: list[str] | None
) -> dict[str, list[np.ndarray]] | None:
    if by_constellation is None or not chosen:
        return by_constellation
    kept = {name: entry for name, entry in by_constellation.items() if name in chosen}
    return kept or None


def _plot_direction(
    axis: Any,
    by_constellation: dict[str, list[np.ndarray]],
    title: str,
    matched_frames: int,
    alpha: float = 0.25,
    marker_size: float = 1.5,
) -> None:
    total = sum(entry[1].size for entry in by_constellation.values())
    # Draw highest-power constellations first so tighter ones land on top.
    # Footprint from the clean TX reference, so it reflects intended power.
    plot_order = sorted(
        by_constellation,
        key=lambda name: float(np.mean(np.abs(by_constellation[name][0]))),
        reverse=True,
    )
    handles: dict[str, Any] = {}
    for name in plot_order:
        received = by_constellation[name][1]
        handles[name] = axis.scatter(
            received.real, received.imag, s=marker_size, alpha=alpha, color=COLORS[name], linewidths=0
        )
    axis.set_title(title, fontsize=11)
    axis.set_xlabel("In-phase")
    axis.set_ylabel("Quadrature")
    axis.axhline(0, color="0.6", linewidth=0.6)
    axis.axvline(0, color="0.6", linewidth=0.6)
    axis.grid(True, alpha=0.25)
    axis.set_aspect("equal", adjustable="datalim")
    ordered_names = [name for name in CONSTELLATION_ORDER if name in handles]
    legend = axis.legend(
        [handles[name] for name in ordered_names],
        [f"{name}" for name in ordered_names],
        fontsize=8,
        loc="upper right",
        markerscale=5,
        framealpha=0.95,
    )
    for handle in getattr(legend, "legend_handles", getattr(legend, "legendHandles", [])):
        handle.set_alpha(1.0)


def _plot_small_multiples(
    by_constellation: dict[str, list[np.ndarray]],
    output_path: Path,
    suptitle: str,
    alpha: float = 0.3,
    marker_size: float = 2.0,
    dpi: int = 170,
) -> None:
    names = [name for name in CONSTELLATION_ORDER if name in by_constellation]
    if not names:
        return
    cols = min(4, len(names))
    rows = (len(names) + cols - 1) // cols
    fig, axes = plt.subplots(rows, cols, figsize=(4 * cols, 4 * rows), constrained_layout=True)
    axes_flat = np.atleast_1d(axes).reshape(-1)
    for axis, name in zip(axes_flat, names):
        received = by_constellation[name][1]
        axis.scatter(
            received.real, received.imag, s=marker_size, alpha=alpha, color=COLORS[name], linewidths=0
        )
        axis.set_title(name, fontsize=12)
        axis.axhline(0, color="0.7", linewidth=0.5)
        axis.axvline(0, color="0.7", linewidth=0.5)
        axis.grid(True, alpha=0.2)
        axis.set_aspect("equal", adjustable="datalim")
    for axis in axes_flat[len(names):]:
        axis.axis("off")
    fig.suptitle(suptitle, fontsize=13)
    fig.savefig(output_path, dpi=dpi)
    plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dataset_dir", type=Path)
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
        type=float,
        default=None,
        help="Target SNR in dB, for the figure title only. Read from configs/BS.yaml when omitted.",
    )
    parser.add_argument("--alpha", type=float, default=0.3, help="Marker alpha (default: 0.3)")
    parser.add_argument("--marker-size", type=float, default=2.0, help="Marker area (default: 2.0)")
    parser.add_argument("--dpi", type=int, default=170, help="Output resolution (default: 170)")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    downlink_by_c, downlink_matches = _collect_downlink(args.dataset_dir)
    uplink_by_c, uplink_matches = _collect_uplink(args.dataset_dir)

    if args.constellation:
        downlink_by_c = _select(downlink_by_c, args.constellation)
        uplink_by_c = _select(uplink_by_c, args.constellation)
        print(f"restricted to: {', '.join(args.constellation)}")

    snr_db = args.snr if args.snr is not None else pcw._snr_from_config(args.dataset_dir)
    snr_tag = f" SNR = {snr_db:g} dB" if snr_db is not None else ""

    fig, axes = plt.subplots(1, 2, figsize=(14, 6.5), constrained_layout=True)
    if uplink_by_c:
        _plot_direction(
            axes[0], uplink_by_c,"bs_uplink constellation", uplink_matches,
            alpha=args.alpha, marker_size=args.marker_size,
        )
    else:
        axes[0].set_title("Uplink — no matched frames", fontsize=11)
        axes[0].axis("off")

    if downlink_by_c:
        _plot_direction(
            axes[1], downlink_by_c, "ue_downlink constellation", downlink_matches,
            alpha=args.alpha, marker_size=args.marker_size,
        )
    else:
        axes[1].set_title("Downlink — no matched frames", fontsize=11)
        axes[1].axis("off")

    fig.suptitle(f"Constellation, {snr_tag}", fontsize=13)
    out_path = args.output / "constellation_scatter.png"
    fig.savefig(out_path, dpi=args.dpi)
    plt.close(fig)
    print(f"wrote {out_path}")

    if downlink_by_c:
        small_multiples_path = args.output / "constellation_scatter_by_type.png"
        _plot_small_multiples(
            downlink_by_c,
            small_multiples_path,
            f"Payload RE downlink constellation, {snr_tag}",
            alpha=args.alpha,
            marker_size=args.marker_size,
            dpi=args.dpi,
        )
        print(f"wrote {small_multiples_path}")

    dropped, total = pcw._CONTROL_RE_STATS["dropped"], pcw._CONTROL_RE_STATS["total"]
    if total:
        print(
            f"control-symbol filter: dropped {dropped:,} of {total:,} payload-region RE "
            f"({100.0 * dropped / total:.1f}%)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
