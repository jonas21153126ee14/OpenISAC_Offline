"""Plot the requested VMware views, marking unavailable failed-run data."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from plot_tdd_target_vmware_results import (
    plot_constellation, plot_errors, plot_rd, plot_switch,
)


def unavailable(path: Path, title: str, message: str, *, constellation=False) -> None:
    fig, ax = plt.subplots(figsize=(7, 5), layout="constrained")
    if constellation:
        ax.set(xlim=(-1.6, 1.6), ylim=(-1.6, 1.6), xlabel="In-phase (I)",
               ylabel="Quadrature (Q)")
        ax.set_aspect("equal", adjustable="box")
        ax.grid(alpha=.2)
    else:
        ax.axis("off")
    ax.text(.5, .5, message, transform=ax.transAxes, ha="center", va="center",
            fontsize=14, color="#a63a35", wrap=True)
    ax.set_title(title)
    fig.savefig(path, dpi=180, bbox_inches="tight")
    plt.close(fig)


def failed_errors(path: Path, scene: str, run: dict) -> dict:
    sent = run["bs_measurement"][0]
    row = run["ue_measurement"][0]
    expected = int(row["packets_expected"])
    failed = int(row["packets_failed"])
    bits = int(row["compared_bits"])
    fig, axes = plt.subplots(2, 1, figsize=(8, 5), layout="constrained")
    axes[0].barh([0], [failed / expected], color="#cf6256", height=.4)
    axes[0].set(xlim=(0, 1), yticks=[], xlabel="Fraction of expected packets",
                title=f"PER = {failed / expected:.0%} ({failed}/{expected} failed)")
    axes[1].axis("off")
    axes[1].text(.5, .5, f"BER unavailable: {bits} decoded bits compared",
                 transform=axes[1].transAxes, ha="center", va="center",
                 fontsize=14, color="#a63a35")
    fig.suptitle(f"{scene.title()} target | failed VMware PRBS run")
    fig.savefig(path, dpi=180, bbox_inches="tight")
    plt.close(fig)
    return dict(packets_sent=int(sent["packets_sent"]), packets_expected=expected,
                packets_successful=int(row["packets_successful"]),
                per=failed / expected, compared_bits=bits, ber_decoded=None)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--single", type=Path, required=True)
    p.add_argument("--dual", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    report = {}
    for scene in ("single", "dual"):
        folder = getattr(args, scene)
        run = json.loads((folder / "run.json").read_text(encoding="utf-8"))
        scene_report = {"run": run}
        try:
            scene_report["rd"] = plot_rd(folder, args.output, scene, run)
        except RuntimeError as exc:
            unavailable(args.output / f"{scene}_rd.png", f"{scene.title()} | Range-Doppler",
                        str(exc))
            scene_report["rd"] = {"unavailable": str(exc)}
        try:
            scene_report["switch"] = plot_switch(folder, args.output, scene, run)
        except RuntimeError as exc:
            unavailable(args.output / f"{scene}_switch.png", f"{scene.title()} | TX/RX",
                        str(exc))
            scene_report["switch"] = {"unavailable": str(exc)}
        samples = np.load(folder / "classified_16qam.npy", allow_pickle=False)
        if len(samples):
            scene_report["constellation"] = plot_constellation(folder, args.output, scene)
        else:
            unavailable(args.output / f"{scene}_constellation.png",
                        f"{scene.title()} | UE downlink constellation",
                        "Unavailable:\n0 classified payload symbols", constellation=True)
            scene_report["constellation"] = {"classified_samples": 0, "valid": False}
        if run["ue_measurement"] and int(run["ue_measurement"][0]["compared_bits"]):
            scene_report["errors"] = plot_errors(folder, args.output, scene, run)
        else:
            scene_report["errors"] = failed_errors(
                args.output / f"{scene}_per_ber.png", scene, run)
        evidence = args.output / f"{scene}_evidence"
        evidence.mkdir(exist_ok=True)
        for name in ("run.json", "BS.yaml", "UE.yaml", "BS.log", "UE.log",
                     "ChannelSimulator.log", "BBoxBridge.log", "switch_events.csv",
                     "classified_16qam.npy"):
            shutil.copy2(folder / name, evidence / name)
        for role in ("BS", "UE"):
            for source in (folder / f"{role}_measure").glob("*_measurement_summary.csv"):
                shutil.copy2(source, evidence / source.name)
            dataset = next((folder / f"{role}_recording").glob("*/dataset.json"))
            shutil.copy2(dataset, evidence / f"{role}_dataset.json")
            stats = dataset.parent / "recorder_stats.json"
            shutil.copy2(stats, evidence / f"{role}_recorder_stats.json")
        report[scene] = scene_report
    (args.output / "analysis.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({scene: {k: v for k, v in value.items() if k != "run"}
                      for scene, value in report.items()}, indent=2))


if __name__ == "__main__":
    main()
