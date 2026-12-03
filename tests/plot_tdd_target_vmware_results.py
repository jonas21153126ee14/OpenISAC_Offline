"""Plot the eight requested figures from recorded VMware TDD scene evidence."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import shutil
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from offline import RadarProcessingConfig, range_doppler_from_channel

COLORS = {"single": "#2466a8", "dual": "#b65d2a"}


def finish(fig, path: Path) -> None:
    fig.savefig(path, dpi=180, bbox_inches="tight")
    plt.close(fig)


def sensing_batches(folder: Path):
    for path in sorted(folder.glob("BS_recording/**/metadata.json")):
        meta = json.loads(path.read_text(encoding="utf-8"))
        if meta.get("record_kind") != "sensing_batch" or meta.get("status") != "complete":
            continue
        artifact = meta.get("artifacts", {}).get("sensing_channel_pre_mti")
        if artifact:
            yield meta, np.load(path.parent / artifact["path"], allow_pickle=False)


def plot_rd(folder: Path, output: Path, scene: str, run: dict) -> dict:
    powers = []
    channels = []
    ranges = velocities = None
    for meta, channel in sensing_batches(folder):
        ofdm, rf, sensing = meta["ofdm"], meta["rf"], meta["sensing"]
        cfg = RadarProcessingConfig(
            sample_rate_hz=ofdm["sample_rate_hz"],
            carrier_frequency_hz=rf["center_frequency_hz"],
            fft_size=ofdm["fft_size"], cp_length=ofdm["cp_length"],
            symbol_stride=sensing["symbol_stride"],
            range_fft_size=sensing["range_fft_size"],
            doppler_fft_size=sensing["doppler_fft_size"],
            monostatic=True, enable_mti=sensing["mti_enabled"],
            range_window=sensing.get("range_window") != "none",
            doppler_window=sensing.get("doppler_window") != "none",
        )
        rd = range_doppler_from_channel(channel, cfg)
        channels.append(channel)
        powers.append(np.abs(np.fft.fftshift(rd.rd_complex, axes=0)) ** 2)
        ranges = rd.range_axis_m
        velocities = np.fft.fftshift(rd.velocity_axis_mps)
    if not powers:
        raise RuntimeError(f"{scene}: no recorded sensing batches with channel data")
    avg = np.mean(powers, axis=0)
    db = 10 * np.log10(np.maximum(avg, 1e-30) / np.max(avg))
    high_rate = run["sample_rate"] >= 100_000_000
    range_limit = 10 if high_rate else 600
    velocity_limit = 5 if high_rate else None
    mask = ranges <= range_limit
    velocity_mask = (np.abs(velocities) <= velocity_limit) if high_rate else np.ones_like(velocities, dtype=bool)
    fig, ax = plt.subplots(figsize=(8.6, 5.7), layout="constrained")
    velocity_step = velocities[1] - velocities[0]
    range_step = ranges[1] - ranges[0]
    visible_velocities = velocities[velocity_mask]
    im = ax.imshow(db[np.ix_(velocity_mask, mask)].T, origin="lower", aspect="auto",
                   extent=[visible_velocities[0]-velocity_step/2,
                           visible_velocities[-1]+velocity_step/2,
                           ranges[0]-range_step/2,
                           ranges[mask][-1]+range_step/2],
                   cmap="viridis", vmin=-45, vmax=0)
    for i, target in enumerate(run["targets"], 1):
        ax.scatter(target["velocity_mps"], target["range_m"], s=105,
                   marker="x", color="white", linewidth=2, zorder=3)
        ax.annotate(f"T{i}: {target['range_m']:g} m, {target['velocity_mps']:+g} m/s",
                    (target["velocity_mps"], target["range_m"]),
                    xytext=(-7, 9) if target["velocity_mps"] > 0 else (7, 9),
                    ha="right" if target["velocity_mps"] > 0 else "left",
                    textcoords="offset points", color="white",
                    fontsize=9, weight="bold")
    ax.set(xlabel="Radial velocity (m/s)", ylabel="Monostatic range (m)",
           title=f"{scene.title()} target | BS range-Doppler | {len(powers)} recorded batches")
    if high_rate:
        ax.set_xlim(-5, 5)
        ax.set_ylim(0, 10)
    fig.colorbar(im, ax=ax, label="Power relative to maximum (dB)")
    finish(fig, output / f"{scene}_rd.png")
    np.savez_compressed(output / f"{scene}_rd_source.npz",
                        sensing_channels=np.stack(channels),
                        range_axis_m=ranges, velocity_axis_mps=velocities,
                        average_relative_power_db=db)
    peaks = []
    for target in run["targets"]:
        ri = int(np.argmin(np.abs(ranges-target["range_m"])))
        vi = int(np.argmin(np.abs(velocities-target["velocity_mps"])))
        rlo, rhi = max(0, ri-1), min(avg.shape[1], ri+2)
        vlo, vhi = max(0, vi-1), min(avg.shape[0], vi+2)
        local = db[vlo:vhi, rlo:rhi]
        di, dj = np.unravel_index(np.argmax(local), local.shape)
        peaks.append(dict(injected=target, peak_range_m=float(ranges[rlo+dj]),
                          peak_velocity_mps=float(velocities[vlo+di]),
                          peak_db_relative=float(local[di, dj])))
    return dict(sensing_batches=len(powers), target_neighborhood_peaks=peaks,
                range_bin_m=float(ranges[1]-ranges[0]),
                velocity_bin_mps=float(velocities[1]-velocities[0]))


def plot_constellation(folder: Path, output: Path, scene: str) -> dict:
    samples = np.load(folder / "classified_16qam.npy", allow_pickle=False)
    samples = samples[np.isfinite(samples)]
    if not len(samples):
        raise RuntimeError(f"{scene}: no classified 16QAM samples")
    points = np.array([complex(i, q) / np.sqrt(10)
                       for i in (-3, -1, 1, 3) for q in (-3, -1, 1, 3)])
    fig, ax = plt.subplots(figsize=(6.3, 6.3), layout="constrained")
    ax.scatter(samples.real, samples.imag, s=8, alpha=.20,
               color=COLORS[scene], label=f"UE classified payload ({len(samples):,})")
    ax.scatter(points.real, points.imag, s=85, marker="+", linewidth=1.8,
               color="#1b2636", label="Ideal 16QAM")
    ax.axhline(0, color="#8a96a8", lw=.6)
    ax.axvline(0, color="#8a96a8", lw=.6)
    ax.set(xlabel="In-phase (I)", ylabel="Quadrature (Q)",
           title=f"{scene.title()} target | UE downlink constellation",
           xlim=(-1.6, 1.6), ylim=(-1.6, 1.6))
    ax.set_aspect("equal", adjustable="box")
    ax.grid(alpha=.2)
    ax.legend(loc="lower right", fontsize=8)
    finish(fig, output / f"{scene}_constellation.png")
    return dict(classified_samples=int(len(samples)),
                nearest_ideal_rms=float(np.sqrt(np.mean(np.min(
                    np.abs(samples[:, None] - points[None, :]) ** 2, axis=1)))))


def plot_switch(folder: Path, output: Path, scene: str, run: dict | None = None) -> dict:
    with (folder / "switch_events.csv").open(newline="", encoding="utf-8") as handle:
        events = list(csv.DictReader(handle))
    times = np.array([float(e["seconds"]) for e in events])
    states = np.array([e["mode"] == "TX" for e in events], dtype=int)
    if not len(times):
        raise RuntimeError(f"{scene}: no mock BBox switch events")
    epoch_wall = run.get("epoch_wall_start_seconds") if run else None
    after_epoch = np.flatnonzero((states == 1) & (times >= epoch_wall)) if epoch_wall is not None else []
    start = times[after_epoch[0]] if len(after_epoch) else times[np.flatnonzero(states)[0]]
    window_s = 5.0 if len(after_epoch) else 2.1
    view = (times >= start) & (times <= start+window_s)
    fig, ax = plt.subplots(figsize=(9.1, 4.3), layout="constrained")
    ax.step(times[view]-start, states[view], where="post", color=COLORS[scene], lw=2)
    ax.scatter(times[view]-start, states[view], color=COLORS[scene], s=16)
    ax.set(xlabel="Wall-clock time from first TX command (s)",
           ylabel="Mock BBox Lite mode", yticks=[0, 1], yticklabels=["RX", "TX"],
           ylim=(-.25, 1.25), xlim=(0, window_s),
           title=f"{scene.title()} target | TX/RX switch messages"
                 + (" during measurement" if len(after_epoch) else ""))
    ax.grid(axis="x", alpha=.22)
    finish(fig, output / f"{scene}_switch.png")
    return dict(events=len(events), tx_commands=int(states.sum()),
                rx_commands=int(len(states)-states.sum()),
                max_wall_gap_s=float(np.max(np.diff(times))) if len(times) > 1 else None,
                first_messages=[e["mode"] for e in events[:12]])


def plot_errors(folder: Path, output: Path, scene: str, run: dict) -> dict:
    rows = [row for row in run["ue_measurement"] if int(row["epoch_id"]) == 1]
    sent = [row for row in run["bs_measurement"] if int(row["epoch_id"]) == 1]
    if len(rows) != 1 or len(sent) != 1:
        raise RuntimeError(f"{scene}: missing PRBS epoch 1 summary")
    row = rows[0]
    expected, success = int(row["packets_expected"]), int(row["packets_successful"])
    failed = int(row["packets_failed"])
    bits, errors = int(row["compared_bits"]), int(row["bit_errors"])
    if int(sent[0]["packets_sent"]) != expected or success + failed != expected or bits == 0:
        raise RuntimeError(f"{scene}: incomplete PRBS count")
    per = failed / expected
    ber = errors / bits
    fig, axes = plt.subplots(2, 1, figsize=(8.6, 5.1), layout="constrained")
    for ax in axes:
        ax.set_xlim(0, 1)
        ax.set_yticks([])
        ax.spines[["top", "right", "left"]].set_visible(False)
        ax.grid(axis="x", alpha=.18)
    axes[0].barh([0], [success/expected], color="#32836e", height=.48,
                 label=f"Successful {success}/{expected}")
    axes[0].barh([0], [per], left=[success/expected], color="#cf6256", height=.48,
                 label=f"Failed {failed}/{expected}")
    axes[0].set_title(f"Packet error rate (PER) = {per:.3%}", loc="left")
    axes[0].legend(loc="lower center", bbox_to_anchor=(.5, -.47), ncol=2, fontsize=9)
    axes[1].barh([0], [(bits-errors)/bits], color="#32836e", height=.48,
                 label=f"Correct bits {bits-errors:,}/{bits:,}")
    axes[1].barh([0], [ber], left=[(bits-errors)/bits], color="#cf6256", height=.48,
                 label=f"Bit errors {errors:,}/{bits:,}")
    axes[1].set_title(f"Decoded bit error rate (BER) = {ber:.3%}", loc="left")
    axes[1].set_xlabel("Fraction of transmitted packets / compared decoded bits")
    axes[1].legend(loc="lower center", bbox_to_anchor=(.5, -.59), ncol=2, fontsize=9)
    fig.suptitle(f"{scene.title()} target | UE downlink PRBS measurement", weight="bold")
    finish(fig, output / f"{scene}_per_ber.png")
    return dict(packets_sent=int(sent[0]["packets_sent"]), packets_expected=expected,
                packets_successful=success, packets_failed=failed, per=per,
                compared_bits=bits, bit_errors=errors, ber_decoded=ber)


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
        report[scene] = dict(
            run=run, rd=plot_rd(folder, args.output, scene, run),
            constellation=plot_constellation(folder, args.output, scene),
            switch=plot_switch(folder, args.output, scene, run),
            errors=plot_errors(folder, args.output, scene, run),
        )
        evidence = args.output / f"{scene}_evidence"
        evidence.mkdir(exist_ok=True)
        for filename in ("run.json", "BS.yaml", "UE.yaml", "BS.log", "UE.log",
                         "ChannelSimulator.log", "BBoxBridge.log", "switch_events.csv",
                         "classified_16qam.npy"):
            shutil.copy2(folder / filename, evidence / filename)
        overview = folder / "equalized_overview.npy"
        if overview.exists():
            shutil.copy2(overview, evidence / overview.name)
        for role in ("BS", "UE"):
            measure = next((folder / f"{role}_measure").glob("*_measurement_summary.csv"))
            shutil.copy2(measure, evidence / measure.name)
            dataset = next((folder / f"{role}_recording").glob("*/dataset.json"))
            shutil.copy2(dataset, evidence / f"{role}_dataset.json")
            stats = dataset.parent / "recorder_stats.json"
            shutil.copy2(stats, evidence / f"{role}_recorder_stats.json")
    (args.output / "analysis.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({key: {k: v for k, v in value.items() if k != "run"}
                      for key, value in report.items()}, indent=2))


if __name__ == "__main__":
    main()
