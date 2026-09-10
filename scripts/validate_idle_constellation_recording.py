#!/usr/bin/env python3
"""Verify actual idle TX alphabets, power, references and unmixed sensing CPIs."""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from offline import DatasetLoader, schema
from analyze_communication_recording import CONSTELLATION_POINTS


def symbol_keys(values):
    return np.rint(values.real * 1e4).astype(np.int64) * 1000000 + np.rint(values.imag * 1e4).astype(np.int64)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    loader = DatasetLoader(args.recording, validate=False)
    tx = loader.list_frames(role=schema.ROLE_BS_DOWNLINK_TX)
    mono = loader.list_frames(role="bs_monostatic_rx_ch0")
    batches = [f for f in mono if f.metadata["record_kind"] == "sensing_batch"]
    pairs = [f for f in mono if f.metadata["record_kind"] == "paired_radio_frame"]
    tx_by_seq = {f.identity["air_frame_seq"]: f for f in tx}
    sampled_indices = set()
    errors, warnings = [], []
    verified_batches = 0
    for batch in batches:
        indices = batch.metadata["sensing"]["selected_symbol_indices"]
        sampled_indices.update(indices)
        n = batch.metadata["ofdm"]["num_symbols"]
        seqs = sorted(set(i // n for i in indices))
        if min(seqs) < min(tx_by_seq) or max(seqs) > max(tx_by_seq):
            continue
        expected = batch.metadata.get("power_control", {}).get("plan_id")
        if any(s not in tx_by_seq for s in seqs):
            errors.append(f"CPI at {indices[0]} contains a missing TX frame")
        elif any(tx_by_seq[s].metadata.get("power_control", {}).get("plan_id") != expected for s in seqs):
            errors.append(f"CPI at {indices[0]} mixes allocation plans")
        else:
            verified_batches += 1
    states, hashes, peak_amplitudes, paprs = {}, {}, [], []
    sources = collections.Counter()
    packet_count, reference_pairs = 0, 0
    for ordinal, frame in enumerate(tx):
        packet_count += len(frame.metadata.get("tx_packets", []))
        candidate = frame.metadata.get("power_control_candidate", {})
        if candidate:
            sources[candidate["source"]] += 1
        grid = np.asarray(frame.load_npy("tx_symbol_grid", mmap_mode=None, required=True))
        hashes[frame.identity["air_frame_seq"]] = hashlib.sha256(grid.tobytes()).hexdigest()
        raw = frame.load_iq("tx_raw_iq", mmap_mode=None, required=True)
        power = np.abs(raw) ** 2
        peak_amplitudes.append(float(np.sqrt(power.max())))
        paprs.append(float(10 * np.log10(power.max() / power.mean())))
        plan = frame.metadata.get("power_control")
        if plan is None:
            continue
        pid = plan["plan_id"]
        if pid not in states:
            shape = (grid.shape[0], 256)
            states[pid] = dict(plan=plan, frames=[], hashes=set(), counts=np.zeros(shape, dtype=np.int64),
                               sampled=np.zeros(shape, dtype=np.int64), energy=np.zeros(grid.shape[0]),
                               fourth=np.zeros(grid.shape[0]), max_error=0.0, examples={})
        state = states[pid]
        state["frames"].append(frame.identity["air_frame_seq"])
        state["hashes"].add(hashes[frame.identity["air_frame_seq"]])
        mask = np.asarray(frame.load_npy("tx_resource_type", mmap_mode=None, required=True)) == schema.RESOURCE_TYPE_PAYLOAD
        names = np.asarray(plan["constellation_names"])
        normalized = grid / np.sqrt(np.asarray(plan["power_linear"]))[:, None]
        first = frame.identity["frame_start_symbol_index"]
        sampled = np.array([first + i in sampled_indices for i in range(grid.shape[1])])
        for name in set(names):
            rows, cols = np.nonzero(mask & (names == name)[:, None])
            values = normalized[rows, cols]
            if not len(values):
                continue
            alphabet = CONSTELLATION_POINTS[name]
            order = np.argsort(symbol_keys(alphabet))
            keys = symbol_keys(alphabet)[order]
            positions = np.searchsorted(keys, symbol_keys(values)).clip(0, len(keys) - 1)
            labels = order[positions]
            mismatch = np.abs(values - alphabet[labels]) > 2e-6
            if mismatch.any():
                labels[mismatch] = np.abs(values[mismatch, None] - alphabet[None, :]).argmin(axis=1)
            state["max_error"] = max(state["max_error"], float(np.max(np.abs(values - alphabet[labels]))))
            np.add.at(state["counts"], (rows, labels), 1)
            keep = sampled[cols]
            np.add.at(state["sampled"], (rows[keep], labels[keep]), 1)
            np.add.at(state["energy"], rows, np.abs(values) ** 2)
            np.add.at(state["fourth"], rows, np.abs(values) ** 4)
            examples = state["examples"].setdefault(name, {})
            unique, offsets = np.unique(labels, return_index=True)
            for label, offset in zip(unique, offsets):
                examples[int(label)] = values[offset]
        if ordinal % 200 == 0:
            print(f"checked {ordinal}/{len(tx)} TX frames", flush=True)
    for frame in pairs:
        seq = frame.identity["air_frame_seq"]
        if seq not in hashes:
            continue
        grid = frame.load_npy("tx_symbol_grid", mmap_mode=None, required=True)
        if hashlib.sha256(grid.tobytes()).hexdigest() != hashes[seq]:
            errors.append(f"sensing reference differs from actual TX grid at {seq}")
        reference_pairs += 1
    plans = []
    for pid, state in states.items():
        plan, counts = state["plan"], state["counts"]
        rows = []
        for sc, name in enumerate(plan["constellation_names"]):
            alphabet = CONSTELLATION_POINTS[name]
            hist = counts[sc, :len(alphabet)]
            total = int(hist.sum())
            if total == 0:  # Reserved pilots are not allocated idle payload RE.
                continue
            covered = int(np.count_nonzero(hist))
            spread = int(hist.max() - hist.min())
            rows.append(dict(subcarrier=sc, constellation=name, alphabet_size=len(alphabet), samples=total,
                             covered=covered, count_spread=spread,
                             sensing_sampled_covered=int(np.count_nonzero(state["sampled"][sc])),
                             mean_power_ratio=float(state["energy"][sc] / total),
                             fourth_moment=float(state["fourth"][sc] / total),
                             ideal_fourth_moment=float(np.mean(np.abs(alphabet)**4))))
            if total < 2 * len(alphabet):
                warnings.append(f"plan {pid} SC {sc}: short recording window")
            elif covered != len(alphabet) or spread > 2:
                errors.append(f"plan {pid} SC {sc}: incomplete/unbalanced alphabet ({covered}, spread {spread})")
        if state["max_error"] > 2e-6:
            errors.append(f"plan {pid}: symbols outside selected alphabet")
        if len(state["hashes"]) != len(state["frames"]):
            errors.append(f"plan {pid}: repeated idle TX frame")
        plans.append(dict(plan_id=pid, first_frame=min(state["frames"]), last_frame=max(state["frames"]),
                          frame_count=len(state["frames"]), unique_grids=len(state["hashes"]),
                          constellation_counts=dict(collections.Counter(plan["constellation_names"])),
                          maximum_symbol_error=state["max_error"], subcarriers=rows))
    events = [json.loads(line) for line in (args.recording / "events.jsonl").read_text().splitlines()]
    event_counts = collections.Counter(e["event"] for e in events)
    stats = json.loads((args.recording / "recorder_stats.json").read_text())
    if packet_count:
        errors.append(f"idle test contained {packet_count} payload packets")
    if len(plans) < 2 or event_counts["power_control_plan_activated_bs"] < 2:
        errors.append("fewer than two recorded/activated local plans")
    if not sources or set(sources) != {"bs_monostatic_csi_standalone"}:
        errors.append("optimizer CSI source was not exclusively standalone monostatic")
    if not reference_pairs or not verified_batches:
        errors.append("missing TX/reference or CPI boundary evidence")
    for name in ("frames_dropped_queue_full", "writer_failures", "frames_not_submitted", "events_dropped_queue_full"):
        if stats[name]:
            errors.append(f"recorder {name}={stats[name]}")
    for name in ("tx_blank_frame", "tx_partial_send", "tx_frame_skip"):
        if event_counts[name]:
            errors.append(f"radio discontinuity {name}={event_counts[name]}")
    report = dict(passed=not errors, recording=str(args.recording.resolve()), errors=errors, warnings=warnings,
                  tx_frames=len(tx), payload_packets=packet_count, matched_reference_pairs=reference_pairs,
                  sensing_batches=len(batches), verified_unmixed_contiguous_batches=verified_batches,
                  csi_sources=dict(sources), events=dict(event_counts), recorder_stats=stats,
                  maximum_tx_complex_amplitude_note="Complex magnitude; not an RF power measurement",
                  maximum_tx_complex_amplitude=max(peak_amplitudes), maximum_frame_papr_db=max(paprs), plans=plans)
    (args.output / "idle_validation.json").write_text(json.dumps(report, indent=2) + "\n")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    names = sorted({name for state in states.values() for name in state["examples"]})
    fig, axes = plt.subplots(1, len(names), figsize=(4.3 * len(names), 4), squeeze=False, layout="constrained")
    for ax, name in zip(axes.flat, names):
        values = np.array([v for state in states.values() for v in state["examples"].get(name, {}).values()])
        ideal = CONSTELLATION_POINTS[name]
        ax.scatter(ideal.real, ideal.imag, s=70, facecolors="none", edgecolors="0.65", label="Selected alphabet")
        ax.scatter(values.real, values.imag, s=12, color="#1662b5", label="Recorded idle TX")
        ax.set(title=f"{name}: {len(ideal)} points", xlabel="I / sqrt(allocated power)", ylabel="Q / sqrt(allocated power)")
        ax.set_aspect("equal"); ax.grid(alpha=.2)
    axes[0, 0].legend(fontsize=8)
    fig.savefig(args.output / "idle_constellations.png", dpi=150)
    plt.close(fig)
    print(json.dumps({k: v for k, v in report.items() if k not in ("plans", "recorder_stats")}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
