#!/usr/bin/env python3
"""Plot the Phase2 Case2 MF/RF allocation in the paper Fig.4 layout."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


COLORS = {
    "QPSK": "#1f4e9e",
    "8PSK": "#17becf",
    "16APSK": "#9bd7ea",
    "16QAM": "#2ca02c",
    "32APSK": "#d95f5f",
    "64QAM": "#f2b134",
    "256QAM": "#8e63b6",
}


def _load(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    datasets = [("MF", _load(args.input / "case2_mf.csv")), ("RF", _load(args.input / "case2_rf.csv"))]
    fig, axes = plt.subplots(2, 1, figsize=(11, 8), sharex=True, constrained_layout=True)
    summary = {}
    for axis, (mode, rows) in zip(axes, datasets):
        x = np.arange(len(rows))
        names = np.asarray([row["constellation"] for row in rows], dtype=object)
        power = np.asarray([float(row["power_linear"]) for row in rows])
        gain = np.asarray([float(row["channel_gain"]) for row in rows])
        for name, color in COLORS.items():
            mask = names == name
            if np.any(mask):
                axis.bar(x[mask], power[mask], width=0.95, color=color, label=name, linewidth=0)
        axis.set_ylabel("Allocated power $P_n$")
        axis.set_title(f"{mode} allocation")
        axis.grid(True, axis="y", alpha=0.25)
        second = axis.twinx()
        second.plot(x, gain, color="red", linewidth=1.0, label="$|H_n|^2$")
        second.set_ylabel("Channel gain $|H_n|^2$", color="red")
        handles, labels = axis.get_legend_handles_labels()
        h2, l2 = second.get_legend_handles_labels()
        axis.legend(handles + h2, labels + l2, ncol=4, fontsize=8, loc="upper right")
        summary[mode] = {
            "constellation_counts": dict(Counter(str(value) for value in names)),
            "average_power": float(np.mean(power)),
            "peak_power": float(np.max(power)),
        }
    axes[-1].set_xlabel("Subcarrier rank (sorted by channel gain)")
    fig.suptitle("Power Control Phase2 Case2 (paper Fig. 4 reproduction)")
    image = args.output / "fig4_case2_reference_mf_rf.png"
    fig.savefig(image, dpi=200)
    plt.close(fig)
    (args.output / "fig4_case2_reference_summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Case2 Fig.4 written: {image}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
