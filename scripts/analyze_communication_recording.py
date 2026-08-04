#!/usr/bin/env python3
"""Analyze every communication artifact available in one OpenISAC experiment."""

from __future__ import annotations

import argparse
import csv
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

import numpy as np

from offline import (
    DatasetLoader,
    compare_iq_and_grid,
    error_vector_magnitude,
    schema,
    symbol_error_rate,
)
from offline_analysis_common import (
    COMMUNICATION_ROLES,
    artifact_coverage,
    choose_directory,
    default_output_dir,
    discover_dataset_roots,
    frame_time_span_seconds,
    issue_rows,
    payload_symbols,
    qpsk_quadrant,
    read_json_if_present,
    write_json,
)


LINKS = (
    ("downlink", schema.ROLE_BS_DOWNLINK_TX, schema.ROLE_UE_DOWNLINK_RX),
    ("uplink", schema.ROLE_UE_UPLINK_TX, schema.ROLE_BS_UPLINK_RX),
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "選擇一次實驗的父資料夾或單一 Dataset，輸出通訊完整性、流量、"
            "Replay、星座圖，以及可由 TX/RX ground truth 正確配對的 BER/BLER/PER/SER/EVM。"
        )
    )
    parser.add_argument("recording", nargs="?", type=Path)
    parser.add_argument("--output", type=Path, help="分析輸出資料夾")
    parser.add_argument("--no-plots", action="store_true", help="略過星座圖 PNG")
    parser.add_argument(
        "--max-constellation-points", type=int, default=200_000,
        help="每個 receiver role 最多繪製的點數（預設 200000）",
    )
    return parser.parse_args(argv)


def _load(selected: Path) -> tuple[list[dict[str, Any]], list[Any]]:
    datasets: list[dict[str, Any]] = []
    communication_frames: list[Any] = []
    for root in discover_dataset_roots(selected):
        loader = DatasetLoader(root, validate=False)
        roles = loader.list_roles()
        frames = [
            frame
            for role in roles
            if role in COMMUNICATION_ROLES
            for frame in loader.list_frames(role=role)
        ]
        if not frames:
            continue
        report = loader.validate()
        per_role = {role: len(loader.list_frames(role=role)) for role in roles}
        node_manifests = [
            read_json_if_present(root / "nodes" / node / "node.json")
            for node in loader.list_nodes()
        ]
        radio_backends = sorted(
            {
                str(node.get("radio_backend"))
                for node in node_manifests
                if isinstance(node, dict) and node.get("radio_backend") is not None
            }
        )
        datasets.append(
            {
                "root": str(root),
                "dataset_id": loader.manifest.get("dataset_id"),
                "status": loader.manifest.get("status"),
                "profile": loader.manifest.get("profile"),
                "start_trigger": loader.manifest.get("start_trigger"),
                "nodes": loader.list_nodes(),
                "radio_backends": radio_backends,
                "roles": {role: count for role, count in per_role.items() if role in COMMUNICATION_ROLES},
                "frame_count": len(frames),
                "artifact_coverage": artifact_coverage(frames),
                "validation_issues": issue_rows(report),
                "gaps": loader.list_gaps(),
                "recorder_stats": read_json_if_present(root / "recorder_stats.json"),
                "loader": loader,
            }
        )
        communication_frames.extend(frames)
    if not datasets:
        raise RuntimeError("選取範圍內沒有通訊 role 的 committed frame")
    return datasets, communication_frames


def _frames_by_role(
    datasets: list[dict[str, Any]],
) -> tuple[dict[str, list[Any]], dict[Path, str]]:
    result: dict[str, list[Any]] = defaultdict(list)
    backend_by_frame: dict[Path, str] = {}
    for dataset in datasets:
        loader = dataset["loader"]
        backend = dataset["radio_backends"][0] if len(dataset["radio_backends"]) == 1 else "unknown"
        for role in COMMUNICATION_ROLES:
            role_frames = loader.list_frames(role=role)
            result[role].extend(role_frames)
            for frame in role_frames:
                backend_by_frame[frame.path] = backend
    return result, backend_by_frame


def _match_by_air_frame_seq(tx_frames: list[Any], rx_frames: list[Any]) -> list[tuple[Any, Any]]:
    tx_by_seq: dict[int, list[Any]] = defaultdict(list)
    rx_by_seq: dict[int, list[Any]] = defaultdict(list)
    for frame in tx_frames:
        value = frame.identity.get("air_frame_seq")
        if isinstance(value, int):
            tx_by_seq[value].append(frame)
    for frame in rx_frames:
        value = frame.identity.get("air_frame_seq")
        if isinstance(value, int):
            rx_by_seq[value].append(frame)
    matches: list[tuple[Any, Any]] = []
    for sequence in sorted(set(tx_by_seq) & set(rx_by_seq)):
        tx_group = sorted(tx_by_seq[sequence], key=lambda f: str(f.path))
        rx_group = sorted(rx_by_seq[sequence], key=lambda f: str(f.path))
        matches.extend(zip(tx_group, rx_group))
    return matches


def _timestamp_alignment_allowed(
    tx_frames: list[Any], rx_frames: list[Any], backend_by_frame: dict[Path, str]
) -> bool:
    frames = tx_frames + rx_frames
    if frames and all(backend_by_frame.get(frame.path) == "sim" for frame in frames):
        return True
    sources = {
        str(frame.metadata.get("rf", {}).get("time_source", ""))
        for frame in frames
    }
    return len(sources) == 1 and next(iter(sources), "") in {"external", "gpsdo"}


def _match_by_radio_time(
    tx_frames: list[Any], rx_frames: list[Any], backend_by_frame: dict[Path, str]
) -> tuple[list[tuple[Any, Any]], dict[str, Any] | None]:
    if not _timestamp_alignment_allowed(tx_frames, rx_frames, backend_by_frame):
        return [], None
    tx = sorted(
        [frame for frame in tx_frames if isinstance(frame.identity.get("radio_time_ns"), int)],
        key=lambda frame: int(frame.identity["radio_time_ns"]),
    )
    rx = sorted(
        [frame for frame in rx_frames if isinstance(frame.identity.get("radio_time_ns"), int)],
        key=lambda frame: int(frame.identity["radio_time_ns"]),
    )
    if not tx or not rx:
        return [], None
    minimum_overlap = 1 if min(len(tx), len(rx)) == 1 else max(2, min(len(tx), len(rx)) // 2)
    candidates: list[tuple[float, int, float, float, list[tuple[Any, Any]]]] = []
    for shift in range(-(len(tx) - 1), len(rx)):
        pairs = [
            (tx[index], rx[index + shift])
            for index in range(len(tx))
            if 0 <= index + shift < len(rx)
        ]
        if len(pairs) < minimum_overlap:
            continue
        offsets = np.asarray(
            [
                int(received.identity["radio_time_ns"])
                - int(transmitted.identity["radio_time_ns"])
                for transmitted, received in pairs
            ],
            dtype=np.float64,
        )
        median_offset = float(np.median(offsets))
        maximum_jitter = float(np.max(np.abs(offsets - median_offset)))
        candidates.append(
            (abs(median_offset), -len(pairs), maximum_jitter, median_offset, pairs)
        )
    if not candidates:
        return [], None
    _, _, maximum_jitter, median_offset, pairs = min(candidates, key=lambda item: item[:3])
    first = pairs[0][0].metadata.get("ofdm", {})
    try:
        frame_duration_ns = (
            (int(first["fft_size"]) + int(first["cp_length"]))
            * int(first["num_symbols"])
            / float(first["sample_rate_hz"])
            * 1.0e9
        )
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        frame_duration_ns = 0.0
    tx_times = np.asarray([int(frame.identity["radio_time_ns"]) for frame in tx], dtype=np.float64)
    rx_times = np.asarray([int(frame.identity["radio_time_ns"]) for frame in rx], dtype=np.float64)
    tx_cadence = float(np.median(np.diff(tx_times))) if tx_times.size > 1 else 0.0
    rx_cadence = float(np.median(np.diff(rx_times))) if rx_times.size > 1 else 0.0
    cadence_ns = max(tx_cadence, rx_cadence)
    if tx_cadence > 0.0 and rx_cadence > 0.0:
        cadence_error = abs(tx_cadence - rx_cadence) / max(tx_cadence, rx_cadence)
        if cadence_error > 0.01:
            return [], {
                "accepted": False,
                "reason": "TX/RX selected-frame cadence differs by more than 1%",
                "tx_cadence_ns": tx_cadence,
                "rx_cadence_ns": rx_cadence,
            }
    jitter_limit_ns = max(1_000.0, frame_duration_ns * 0.01, cadence_ns * 0.001)
    offset_limit_ns = max(frame_duration_ns * 10.0, cadence_ns, 1_000_000.0)
    if maximum_jitter > jitter_limit_ns or abs(median_offset) > offset_limit_ns:
        return [], {
            "accepted": False,
            "median_offset_ns": median_offset,
            "maximum_jitter_ns": maximum_jitter,
            "jitter_limit_ns": jitter_limit_ns,
            "offset_limit_ns": offset_limit_ns,
        }
    return pairs, {
        "accepted": True,
        "median_offset_ns": median_offset,
        "maximum_jitter_ns": maximum_jitter,
        "jitter_limit_ns": jitter_limit_ns,
        "offset_limit_ns": offset_limit_ns,
    }


def _load_bit_bytes(frame: Any, artifact: str) -> np.ndarray | None:
    raw = frame.load_bytes(artifact, required=False)
    if raw is None:
        return None
    values = np.frombuffer(raw, dtype=np.uint8)
    if artifact == "rx_hard_bits" or artifact.startswith("tx_"):
        return values
    return np.unpackbits(values, bitorder="big")


def _coded_bits_from_llr(tx_frame: Any, rx_frame: Any) -> tuple[np.ndarray, np.ndarray] | None:
    """Align packet payload coded bits with receiver payload-resource LLRs."""

    llr = rx_frame.load_npy("llr", mmap_mode=None, required=False)
    if llr is None:
        llr = rx_frame.load_npy("llr_i16", mmap_mode=None, required=False)
    tx_coded = _load_bit_bytes(tx_frame, "tx_coded_bits")
    packets = tx_frame.metadata.get("tx_packets", [])
    if llr is None or tx_coded is None or not isinstance(packets, list):
        return None
    llr_values = np.asarray(llr).reshape(-1)
    references: list[np.ndarray] = []
    received: list[np.ndarray] = []
    for packet in packets:
        if not isinstance(packet, dict):
            continue
        try:
            coded_offset = int(packet["coded_bit_offset"])
            coded_count = int(packet["coded_bit_count"])
            qpsk_offset = int(packet["qpsk_offset"])
            qpsk_count = int(packet["qpsk_count"])
        except (KeyError, TypeError, ValueError):
            continue
        if coded_count <= 0 or coded_count % 2 != 0:
            continue
        coded_qpsk = coded_count // 2
        control_qpsk = qpsk_count - coded_qpsk
        llr_start = 2 * (qpsk_offset + control_qpsk)
        if (
            control_qpsk < 0
            or coded_offset < 0
            or coded_offset + coded_count > tx_coded.size
            or llr_start < 0
            or llr_start + coded_count > llr_values.size
        ):
            continue
        references.append(tx_coded[coded_offset : coded_offset + coded_count])
        received.append((llr_values[llr_start : llr_start + coded_count] < 0).astype(np.uint8))
    if not references:
        return None
    return np.concatenate(references), np.concatenate(received)


def _aggregate_link_metrics(
    direction: str,
    tx_frames: list[Any],
    rx_frames: list[Any],
    backend_by_frame: dict[Path, str],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    matches = _match_by_air_frame_seq(tx_frames, rx_frames)
    matching_key = "air_frame_seq" if matches else None
    timestamp_alignment = None
    time_aligned_frames = 0
    if not matches:
        time_pairs, timestamp_alignment = _match_by_radio_time(
            tx_frames, rx_frames, backend_by_frame
        )
        time_aligned_frames = len(time_pairs)
    rows: list[dict[str, Any]] = []
    evm_error_energy = 0.0
    evm_reference_energy = 0.0
    symbol_errors = symbol_count = 0
    coded_bit_errors = coded_bit_count = 0
    block_errors = block_count = 0
    information_bit_errors = information_bit_count = 0
    packet_errors = packet_count = 0
    metric_errors: list[str] = []
    strong_packet_identity = bool(matches)

    for tx, rx in matches:
        row: dict[str, Any] = {
            "direction": direction,
            "air_frame_seq": tx.identity.get("air_frame_seq"),
            "tx_frame": str(tx.path),
            "rx_frame": str(rx.path),
        }
        try:
            reference, received = payload_symbols(tx, rx)
            evm = error_vector_magnitude(reference, received)
            ser = symbol_error_rate(qpsk_quadrant(reference), qpsk_quadrant(received))
            evm_error_energy += evm.numerator
            evm_reference_energy += evm.denominator
            symbol_errors += ser.numerator
            symbol_count += ser.denominator
            row.update(
                {
                    "payload_symbols": ser.denominator,
                    "symbol_errors": ser.numerator,
                    "ser": ser.rate,
                    "evm_rms": evm.rate,
                    "evm_db": evm.evm_db,
                }
            )
        except Exception as exc:
            row["symbol_metric_error"] = str(exc)

        tx_coded = _load_bit_bytes(tx, "tx_coded_bits") if strong_packet_identity else None
        rx_hard = _load_bit_bytes(rx, "rx_hard_bits") if strong_packet_identity else None
        coded_source = "rx_hard_bits"
        if strong_packet_identity and tx_coded is not None and rx_hard is None:
            aligned = _coded_bits_from_llr(tx, rx)
            if aligned is not None:
                tx_coded, rx_hard = aligned
                coded_source = "hard decisions derived from payload-resource LLR"
        if strong_packet_identity and tx_coded is not None and rx_hard is not None:
            count = min(tx_coded.size, rx_hard.size)
            if count:
                errors = int(np.count_nonzero(tx_coded[:count] != rx_hard[:count]))
                coded_bit_errors += errors
                coded_bit_count += int(count)
                ldpc_n = int(tx.metadata.get("waveform", {}).get("ldpc_n", 1008))
                current_blocks = math.ceil(count / max(1, ldpc_n))
                current_block_errors = sum(
                    bool(np.any(tx_coded[start : start + ldpc_n] != rx_hard[start : start + ldpc_n]))
                    for start in range(0, count, ldpc_n)
                )
                block_errors += int(current_block_errors)
                block_count += current_blocks
                row.update(
                    {
                        "coded_bits": int(count),
                        "coded_bit_source": coded_source,
                        "coded_bit_errors": errors,
                        "coded_ber": errors / count,
                        "blocks": current_blocks,
                        "block_errors": int(current_block_errors),
                        "bler": current_block_errors / current_blocks,
                    }
                )

        tx_payload = tx.load_bytes("tx_payload", required=False) if strong_packet_identity else None
        decoded = rx.load_bytes("decoded_payload", required=False) if strong_packet_identity else None
        if tx_payload is not None and decoded is not None:
            packet_count += 1
            different = tx_payload != decoded
            packet_errors += int(different)
            tx_payload_bits = np.unpackbits(np.frombuffer(tx_payload, dtype=np.uint8), bitorder="big")
            decoded_bits = np.unpackbits(np.frombuffer(decoded, dtype=np.uint8), bitorder="big")
            count = min(tx_payload_bits.size, decoded_bits.size)
            errors = int(np.count_nonzero(tx_payload_bits[:count] != decoded_bits[:count]))
            errors += abs(int(tx_payload_bits.size) - int(decoded_bits.size))
            denominator = max(int(tx_payload_bits.size), int(decoded_bits.size))
            information_bit_errors += errors
            information_bit_count += denominator
            row.update(
                {
                    "packet_error": bool(different),
                    "information_bits": denominator,
                    "information_bit_errors": errors,
                    "information_ber": None if denominator == 0 else errors / denominator,
                }
            )
        rows.append(row)

    if not matches:
        metric_errors.append(
            "TX/RX 沒有共同 air_frame_seq。radio_time_ns 固定偏移只用於時間軸診斷，"
            "不足以證明 packet/bit identity；未以資料夾順序猜測，因此 ground-truth "
            "BER/BLER/PER/SER/EVM 不可用。請使用 receiver_diagnostics 的明確標示 "
            "decision-directed EVM 作為無真值品質指標。"
        )
    result: dict[str, Any] = {
        "tx_frames": len(tx_frames),
        "rx_frames": len(rx_frames),
        "matched_frames": len(matches),
        "time_aligned_frames": time_aligned_frames,
        "matching_key": matching_key,
        "timestamp_alignment": timestamp_alignment,
        "ser": None if symbol_count == 0 else symbol_errors / symbol_count,
        "symbol_errors": symbol_errors,
        "symbols": symbol_count,
        "evm_rms": None,
        "evm_db": None,
        "coded_ber": None if coded_bit_count == 0 else coded_bit_errors / coded_bit_count,
        "coded_bit_errors": coded_bit_errors,
        "coded_bits": coded_bit_count,
        "bler": None if block_count == 0 else block_errors / block_count,
        "block_errors": block_errors,
        "blocks": block_count,
        "information_ber": (
            None if information_bit_count == 0
            else information_bit_errors / information_bit_count
        ),
        "information_bit_errors": information_bit_errors,
        "information_bits": information_bit_count,
        "per": None if packet_count == 0 else packet_errors / packet_count,
        "packet_errors": packet_errors,
        "packets": packet_count,
        "unavailable_reasons": metric_errors,
    }
    if evm_reference_energy > 0.0:
        result["evm_rms"] = math.sqrt(evm_error_energy / evm_reference_energy)
        result["evm_db"] = 20.0 * math.log10(result["evm_rms"]) if result["evm_rms"] else None
    return result, rows


def _receiver_diagnostics(frames_by_role: dict[str, list[Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    result: dict[str, Any] = {}
    replay_rows: list[dict[str, Any]] = []
    for role in (schema.ROLE_UE_DOWNLINK_RX, schema.ROLE_BS_UPLINK_RX):
        frames = frames_by_role.get(role, [])
        tx_role = (
            schema.ROLE_BS_DOWNLINK_TX
            if role == schema.ROLE_UE_DOWNLINK_RX
            else schema.ROLE_UE_UPLINK_TX
        )
        resource_map = None
        for tx_frame in frames_by_role.get(tx_role, []):
            resource_map = tx_frame.load_npy("tx_resource_type", mmap_mode=None, required=False)
            if resource_map is not None:
                resource_map = np.asarray(resource_map)
                break
        llr_values = decoded_bytes = 0
        finite_llr = True
        replay_ok = replay_failed = 0
        replay_max_abs = replay_max_rms = 0.0
        dd_error_energy = 0.0
        dd_reference_energy = 0.0
        for frame in frames:
            for artifact in ("llr", "llr_i16"):
                values = frame.load_npy(artifact, mmap_mode=None, required=False)
                if values is not None:
                    array = np.asarray(values)
                    llr_values += int(array.size)
                    finite_llr = finite_llr and bool(np.isfinite(array).all())
            payload = frame.load_bytes("decoded_payload", required=False)
            decoded_bytes += 0 if payload is None else len(payload)
            equalized = frame.load_npy("rx_equalized_grid", mmap_mode=None, required=False)
            if equalized is not None and resource_map is not None:
                equalized = np.asarray(equalized)
                if equalized.shape == resource_map.shape:
                    mask = (
                        (resource_map == schema.RESOURCE_TYPE_PAYLOAD)
                        & np.isfinite(equalized.real)
                        & np.isfinite(equalized.imag)
                        & (np.abs(equalized) > 1.0e-8)
                    )
                    values = equalized[mask]
                    if values.size:
                        level = np.float32(1.0 / math.sqrt(2.0))
                        ideal = (
                            np.where(values.real < 0.0, -level, level)
                            + 1j * np.where(values.imag < 0.0, -level, level)
                        )
                        dd_error_energy += float(np.vdot(values - ideal, values - ideal).real)
                        dd_reference_energy += float(np.vdot(ideal, ideal).real)
            if frame.has_artifact("rx_raw_iq") and frame.has_artifact("rx_symbol_grid"):
                row = {"role": role, "frame": str(frame.path)}
                try:
                    comparison = compare_iq_and_grid(frame)
                    row.update(comparison)
                    replay_ok += int(bool(comparison["allclose"]))
                    replay_failed += int(not bool(comparison["allclose"]))
                    replay_max_abs = max(replay_max_abs, float(comparison["max_abs_error"]))
                    replay_max_rms = max(replay_max_rms, float(comparison["rms_error"]))
                except Exception as exc:
                    row["error"] = str(exc)
                    replay_failed += 1
                replay_rows.append(row)
        duration = frame_time_span_seconds(frames)
        dd_evm = (
            None if dd_reference_energy == 0.0
            else math.sqrt(dd_error_energy / dd_reference_energy)
        )
        result[role] = {
            "frames": len(frames),
            "capture_span_s": duration,
            "decoded_payload_bytes": decoded_bytes,
            "decoded_goodput_bps": (
                None if duration is None else decoded_bytes * 8.0 / duration
            ),
            "llr_values": llr_values,
            "llr_all_finite": finite_llr if llr_values else None,
            "decision_directed_qpsk_evm_rms": dd_evm,
            "decision_directed_qpsk_evm_db": (
                None if dd_evm is None or dd_evm == 0.0 else 20.0 * math.log10(dd_evm)
            ),
            "decision_directed_qpsk_snr_db_approx": (
                None if dd_evm is None or dd_evm == 0.0 else -20.0 * math.log10(dd_evm)
            ),
            "decision_directed_note": (
                "uses nearest ideal QPSK point on payload resources; does not replace ground-truth SER/BER"
            ),
            "replay_compared_frames": replay_ok + replay_failed,
            "replay_allclose_frames": replay_ok,
            "replay_failed_frames": replay_failed,
            "replay_max_abs_error": replay_max_abs if replay_rows else None,
            "replay_max_rms_error": replay_max_rms if replay_rows else None,
        }
    return result, replay_rows


def _plot_constellations(
    output: Path,
    frames_by_role: dict[str, list[Any]],
    maximum_points: int,
) -> list[str]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    created: list[str] = []
    for role in (schema.ROLE_UE_DOWNLINK_RX, schema.ROLE_BS_UPLINK_RX):
        chunks: list[np.ndarray] = []
        remaining = maximum_points
        for frame in frames_by_role.get(role, []):
            values = frame.load_npy("rx_equalized_grid", mmap_mode=None, required=False)
            if values is None:
                continue
            flat = np.asarray(values).reshape(-1)
            flat = flat[np.isfinite(flat.real) & np.isfinite(flat.imag)]
            if flat.size > remaining:
                stride = max(1, math.ceil(flat.size / max(1, remaining)))
                flat = flat[::stride][:remaining]
            chunks.append(flat)
            remaining -= flat.size
            if remaining <= 0:
                break
        if not chunks:
            continue
        points = np.concatenate(chunks)
        fig, ax = plt.subplots(figsize=(7, 7), constrained_layout=True)
        ax.scatter(points.real, points.imag, s=2, alpha=0.25, rasterized=True)
        ax.axhline(0.0, color="0.7", linewidth=0.7)
        ax.axvline(0.0, color="0.7", linewidth=0.7)
        ax.set_aspect("equal", adjustable="datalim")
        ax.set_xlabel("In-phase")
        ax.set_ylabel("Quadrature")
        ax.set_title(f"{role}: recorded post-equalizer grid ({points.size} RE)")
        ax.grid(True, alpha=0.2)
        path = output / f"constellation_{role}.png"
        fig.savefig(path, dpi=160)
        plt.close(fig)
        created.append(str(path))
    return created


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    columns = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns or ["direction"])
        writer.writeheader()
        writer.writerows(rows)


def analyze(selected: Path, output: Path, *, plots: bool, max_points: int) -> dict[str, Any]:
    datasets, _ = _load(selected)
    output.mkdir(parents=True, exist_ok=True)
    frames, backend_by_frame = _frames_by_role(datasets)
    link_reports: dict[str, Any] = {}
    metric_rows: list[dict[str, Any]] = []
    for direction, tx_role, rx_role in LINKS:
        link_reports[direction], current_rows = _aggregate_link_metrics(
            direction, frames.get(tx_role, []), frames.get(rx_role, []), backend_by_frame
        )
        metric_rows.extend(current_rows)
    receiver_report, replay_rows = _receiver_diagnostics(frames)
    plots_created = [] if not plots else _plot_constellations(output, frames, max_points)

    public_datasets = [{key: value for key, value in item.items() if key != "loader"} for item in datasets]
    report = {
        "analysis": "OpenISAC communication recording",
        "selected_path": str(selected),
        "output_dir": str(output),
        "datasets": public_datasets,
        "role_frame_counts": {role: len(items) for role, items in sorted(frames.items())},
        "links": link_reports,
        "receiver_diagnostics": receiver_report,
        "replay_frames": replay_rows,
        "plots": plots_created,
        "metric_policy": {
            "ground_truth_matching": (
                "shared air_frame_seq only; constant-offset radio_time_ns is timeline "
                "diagnostics only, even for sim or a shared external/gpsdo time source"
            ),
            "no_order_guessing": True,
            "unavailable_value": None,
        },
    }
    write_json(output / "communication_report.json", report)
    _write_csv(output / "communication_frame_metrics.csv", metric_rows)
    _write_csv(
        output / "communication_receiver_metrics.csv",
        [{"role": role, **metrics} for role, metrics in receiver_report.items()],
    )
    write_json(output / "communication_replay.json", replay_rows)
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
        else default_output_dir(selected, "communication")
    )
    try:
        report = analyze(
            selected,
            output,
            plots=not args.no_plots,
            max_points=max(1, args.max_constellation_points),
        )
    except Exception as exc:
        print(f"通訊分析失敗：{exc}", file=sys.stderr)
        return 1
    print(f"通訊分析完成：{output}")
    for direction, metrics in report["links"].items():
        print(
            f"  {direction}: TX={metrics['tx_frames']} RX={metrics['rx_frames']} "
            f"matched={metrics['matched_frames']} BER={metrics['information_ber']} "
            f"SER={metrics['ser']} EVM(dB)={metrics['evm_db']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
