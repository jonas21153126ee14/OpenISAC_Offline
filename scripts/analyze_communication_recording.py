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
import yaml

from offline import (
    DatasetLoader,
    compare_iq_and_grid,
    error_vector_magnitude,
    schema,
)
from offline_analysis_common import (
    COMMUNICATION_ROLES,
    artifact_coverage,
    choose_directory,
    default_output_dir,
    discover_dataset_roots,
    frame_time_span_seconds,
    issue_rows,
    live_message,
    open_plot,
    read_json_if_present,
    write_json,
)


LINKS = (
    ("downlink", schema.ROLE_BS_DOWNLINK_TX, schema.ROLE_UE_DOWNLINK_RX),
    ("uplink", schema.ROLE_UE_UPLINK_TX, schema.ROLE_BS_UPLINK_RX),
)

CONSTELLATION_COLORS = {
    "QPSK": "#1f77b4",
    "16QAM": "#ff7f0e",
    "64QAM": "#2ca02c",
    "256QAM": "#d62728",
    "8APSK": "#9467bd",
    "16APSK": "#8c564b",
    "32APSK": "#e377c2",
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
NON_PAYLOAD_LABEL = "Control / pilot / other RE"
UNKNOWN_CONSTELLATION_LABEL = "Unknown constellation"
MAX_CONSTELLATION_PLOT_FRAME_STRATA = 256
_NEAREST_NEIGHBOR_WORKING_SET_BYTES = 64 * 1024 * 1024
# LdpcPacketFraming::kControlBits in include/OFDMCore.hpp.  Receiver LLRs are
# stored as protocol control bits followed by coded payload bits for each
# packet, independent of the payload constellation.
PACKET_CONTROL_BITS = 256


def _gray_to_binary(gray: int) -> int:
    value = gray
    while gray:
        gray >>= 1
        value ^= gray
    return value


def _finish_constellation(symbols: np.ndarray) -> np.ndarray:
    values = np.asarray(symbols, dtype=np.complex128)
    values = values - np.mean(values)
    energy = float(np.mean(np.abs(values) ** 2))
    if not math.isfinite(energy) or energy <= 0.0:
        raise ValueError("constellation has invalid average energy")
    return values / math.sqrt(energy)


def _square_qam(bits_per_symbol: int) -> np.ndarray:
    axis_bits = bits_per_symbol // 2
    side = 1 << axis_bits
    mask = side - 1
    symbols = np.empty(1 << bits_per_symbol, dtype=np.complex128)
    for label in range(symbols.size):
        i_level = (side - 1) - 2 * _gray_to_binary((label >> axis_bits) & mask)
        q_level = (side - 1) - 2 * _gray_to_binary(label & mask)
        symbols[label] = complex(i_level, q_level)
    return _finish_constellation(symbols)


def _apsk(
    bits_per_symbol: int,
    points_per_ring: tuple[int, ...],
    radii: tuple[float, ...],
    phase_degrees: tuple[float, ...] | None = None,
) -> np.ndarray:
    if phase_degrees is not None and len(phase_degrees) != len(radii):
        raise ValueError("APSK phase count does not match ring count")
    symbols: list[complex] = []
    for ring, radius in enumerate(radii):
        count = points_per_ring[ring]
        phase_offset = (
            (0.0 if ring % 2 == 0 else math.pi / count)
            if phase_degrees is None
            else math.radians(phase_degrees[ring])
        )
        for index in range(count):
            phase = 2.0 * math.pi * index / count + phase_offset
            symbols.append(complex(radius * math.cos(phase), radius * math.sin(phase)))
    if len(symbols) != 1 << bits_per_symbol:
        raise ValueError("APSK ring population does not match bit width")
    return _finish_constellation(np.asarray(symbols))


def _table_i_apsk(
    bits_per_symbol: int,
    alpha_m: int,
    b: float,
    c: float,
    phase_degrees: tuple[float, ...] | None = None,
) -> np.ndarray:
    point_count = 1 << bits_per_symbol
    ring_count = math.floor(math.sqrt((1 << (bits_per_symbol + 1)) / alpha_m))
    points_per_ring = [alpha_m * ring for ring in range(1, ring_count + 1)]
    points_per_ring[-1] = point_count - sum(points_per_ring[:-1])
    radii = [ring - c * math.sqrt(ring) + b for ring in range(1, ring_count + 1)]
    if any(count <= 0 for count in points_per_ring) or any(
        right <= left for left, right in zip(radii, radii[1:])
    ):
        raise ValueError("invalid Table-I APSK geometry")
    phases = (0.0,) * ring_count if phase_degrees is None else phase_degrees
    return _apsk(
        bits_per_symbol, tuple(points_per_ring), tuple(radii), tuple(phases)
    )


# Must mirror src/power_control/Constellation.cpp exactly.
CONSTELLATION_POINTS = {
    "QPSK": _square_qam(2),
    "16QAM": _square_qam(4),
    "64QAM": _square_qam(6),
    "256QAM": _square_qam(8),
    "8APSK": _apsk(3, (4, 4), (1.0, 2.85)),
    "16APSK": _apsk(4, (4, 12), (1.0, 1.90)),
    "32APSK": _apsk(5, (8, 8, 16), (1.0, 1.50, 2.00)),
    "A-64APSK": _table_i_apsk(6, 16, 0.50, 0.0),
    "B-64APSK": _table_i_apsk(6, 5, 0.50, 0.75),
    "C-64APSK": _table_i_apsk(6, 5, 1.25, 2.0),
    "D-16APSK": _table_i_apsk(4, 4, 1.0, 0.75),
    "E-16APSK": _table_i_apsk(4, 5, 0.50, 1.25),
    "F-16APSK": _table_i_apsk(4, 8, 0.25, 0.75),
    "B-64APSK-offset": _table_i_apsk(
        6, 5, 0.50, 0.75, (0.0, 18.0, 12.0, 9.0, 12.8571428571)
    ),
    "C-64APSK-offset": _table_i_apsk(
        6, 5, 1.25, 2.0, (0.0, 18.0, 12.0, 9.0, 12.8571428571)
    ),
    "D-16APSK-offset": _table_i_apsk(4, 4, 1.0, 0.75, (0.0, 15.0)),
}
COMMUNICATION_PLOT_ROLES = (
    (
        schema.ROLE_BS_DOWNLINK_TX,
        "downlink",
        schema.ROLE_BS_DOWNLINK_TX,
        "tx_symbol_grid",
        "transmitter grid",
    ),
    (
        schema.ROLE_UE_DOWNLINK_RX,
        "downlink",
        schema.ROLE_BS_DOWNLINK_TX,
        "rx_equalized_grid",
        "post-equalizer",
    ),
    (
        schema.ROLE_UE_UPLINK_TX,
        "uplink",
        schema.ROLE_UE_UPLINK_TX,
        "tx_symbol_grid",
        "transmitter grid",
    ),
    (
        schema.ROLE_BS_UPLINK_RX,
        "uplink",
        schema.ROLE_UE_UPLINK_TX,
        "rx_equalized_grid",
        "post-equalizer",
    ),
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
        "--no-open-plots",
        action="store_true",
        help="產生圖片但不要呼叫桌面圖片檢視器（自動化／SSH headless 測試用）",
    )
    parser.add_argument(
        "--allow-anomalies",
        action="store_true",
        help="偵測到資料不完整或指標不合理時仍以 exit code 0 結束",
    )
    parser.add_argument(
        "--minimum-match-ratio",
        type=float,
        default=0.80,
        help="TX/RX 都存在時允許的最低配對比例（預設 0.80）",
    )
    parser.add_argument(
        "--maximum-ber",
        type=float,
        default=0.10,
        help="coded BER 或 payload BER 的失敗門檻（預設 0.10）",
    )
    parser.add_argument(
        "--maximum-ser",
        type=float,
        default=0.10,
        help="payload SER 的失敗門檻（預設 0.10）",
    )
    parser.add_argument(
        "--max-constellation-points", type=int, default=200_000,
        help=(
            "每張圖跨完整錄製分層／均勻取樣後最多繪製的點數"
            "（預設 200000）"
        ),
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


def _packet_sequences(frame: Any, field: str) -> set[int]:
    packets = frame.metadata.get(field, [])
    if not isinstance(packets, list):
        return set()
    result: set[int] = set()
    for packet in packets:
        if not isinstance(packet, dict):
            continue
        if not schema.is_user_payload_packet_flags(packet.get("flags")):
            continue
        value = packet.get("packet_sequence")
        if isinstance(value, int):
            result.add(value & 0xFFFF)
    return result


def _has_user_payload(frame: Any, field: str) -> bool:
    packets = frame.metadata.get(field, [])
    return isinstance(packets, list) and any(
        isinstance(packet, dict)
        and schema.is_user_payload_packet_flags(packet.get("flags"))
        for packet in packets
    )


def _match_by_packet_sequence(
    tx_frames: list[Any], rx_frames: list[Any]
) -> list[tuple[Any, Any]]:
    """Match captures by decoded protocol packet sequence, not folder order."""

    tx_by_sequence: dict[int, list[Any]] = defaultdict(list)
    rx_by_sequence: dict[int, list[Any]] = defaultdict(list)
    for frame in tx_frames:
        for sequence in _packet_sequences(frame, "tx_packets"):
            tx_by_sequence[sequence].append(frame)
    for frame in rx_frames:
        for sequence in _packet_sequences(frame, "rx_packets"):
            rx_by_sequence[sequence].append(frame)

    pair_scores: dict[tuple[Path, Path], tuple[int, Any, Any]] = {}
    for sequence in sorted(set(tx_by_sequence) & set(rx_by_sequence)):
        for transmitted in tx_by_sequence[sequence]:
            for received in rx_by_sequence[sequence]:
                key = (transmitted.path, received.path)
                previous = pair_scores.get(key)
                pair_scores[key] = (
                    1 if previous is None else previous[0] + 1,
                    transmitted,
                    received,
                )

    # Greedy maximum-overlap assignment. A capture can appear only once; this
    # also handles a frame containing more than one packet without duplicates.
    assigned_tx: set[Path] = set()
    assigned_rx: set[Path] = set()
    matches: list[tuple[Any, Any]] = []
    for _, transmitted, received in sorted(
        pair_scores.values(), key=lambda item: (-item[0], str(item[1].path), str(item[2].path))
    ):
        if transmitted.path in assigned_tx or received.path in assigned_rx:
            continue
        assigned_tx.add(transmitted.path)
        assigned_rx.add(received.path)
        matches.append((transmitted, received))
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
    # The old implementation materialized a pair list for every possible shift,
    # requiring O(N^2) memory for long recordings. Because overlap count is the
    # primary ordering key, only shifts with the maximum possible overlap can
    # win. Evaluate those with one reusable offset vector, retain only the best
    # shift, and materialize its frame pairs once.
    maximum_overlap = min(len(tx), len(rx))
    if len(rx) >= len(tx):
        shifts = range(0, len(rx) - len(tx) + 1)
    else:
        shifts = range(-(len(tx) - len(rx)), 1)
    tx_times = np.asarray([int(frame.identity["radio_time_ns"]) for frame in tx], dtype=np.float64)
    rx_times = np.asarray([int(frame.identity["radio_time_ns"]) for frame in rx], dtype=np.float64)
    best: tuple[float, float, float, int] | None = None
    for shift in shifts:
        tx_start = max(0, -shift)
        rx_start = tx_start + shift
        offsets = (
            rx_times[rx_start : rx_start + maximum_overlap]
            - tx_times[tx_start : tx_start + maximum_overlap]
        )
        median_offset = float(np.median(offsets))
        maximum_jitter = float(np.max(np.abs(offsets - median_offset)))
        candidate = (maximum_jitter, abs(median_offset), median_offset, shift)
        if best is None or candidate[:2] < best[:2]:
            best = candidate
    if best is None:
        return [], None
    maximum_jitter, _, median_offset, best_shift = best
    tx_start = max(0, -best_shift)
    rx_start = tx_start + best_shift
    pairs = [
        (tx[tx_start + index], rx[rx_start + index])
        for index in range(maximum_overlap)
    ]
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
    # Without a decoded-packet anchor, an arbitrarily large constant shift is
    # ambiguous: every shift of a periodic frame stream looks equally valid.
    # Limit this fallback to a short physical/pipeline delay. Long process
    # startup gaps do not alter a simulator's shared radio timestamps.
    offset_limit_ns = max(frame_duration_ns * 10.0, cadence_ns, 1_000_000.0)
    if maximum_jitter > jitter_limit_ns or (
        abs(median_offset) > offset_limit_ns
    ):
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


def _match_by_anchored_radio_time(
    tx_frames: list[Any],
    rx_frames: list[Any],
    anchor_pairs: list[tuple[Any, Any]],
) -> tuple[list[tuple[Any, Any]], dict[str, Any] | None]:
    """Extend packet matches using their measured TX→RX radio-time offset."""

    offsets = [
        int(rx.identity["radio_time_ns"]) - int(tx.identity["radio_time_ns"])
        for tx, rx in anchor_pairs
        if isinstance(tx.identity.get("radio_time_ns"), int)
        and isinstance(rx.identity.get("radio_time_ns"), int)
    ]
    if not offsets:
        return [], None
    median_offset = float(np.median(np.asarray(offsets, dtype=np.float64)))
    anchor_jitter = float(
        np.max(np.abs(np.asarray(offsets, dtype=np.float64) - median_offset))
    )
    first = anchor_pairs[0][0].metadata.get("ofdm", {})
    try:
        frame_duration_ns = (
            (int(first["fft_size"]) + int(first["cp_length"]))
            * int(first["num_symbols"])
            / float(first["sample_rate_hz"])
            * 1.0e9
        )
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        frame_duration_ns = 0.0
    tolerance_ns = max(1_000.0, frame_duration_ns * 0.01)
    if anchor_jitter > tolerance_ns:
        return [], {
            "accepted": False,
            "reason": "packet-sequence anchor radio-time offset is not stable",
            "median_offset_ns": median_offset,
            "maximum_jitter_ns": anchor_jitter,
            "jitter_limit_ns": tolerance_ns,
        }

    available_rx = {
        frame.path: frame
        for frame in rx_frames
        if isinstance(frame.identity.get("radio_time_ns"), int)
    }
    matches: list[tuple[Any, Any]] = []
    for transmitted in sorted(
        tx_frames,
        key=lambda frame: int(frame.identity.get("radio_time_ns", 0)),
    ):
        tx_time = transmitted.identity.get("radio_time_ns")
        if not isinstance(tx_time, int) or not available_rx:
            continue
        expected = float(tx_time) + median_offset
        received = min(
            available_rx.values(),
            key=lambda frame: abs(float(frame.identity["radio_time_ns"]) - expected),
        )
        error = abs(float(received.identity["radio_time_ns"]) - expected)
        if error <= tolerance_ns:
            matches.append((transmitted, received))
            del available_rx[received.path]
    return matches, {
        "accepted": True,
        "source": "packet_sequence_anchor",
        "median_offset_ns": median_offset,
        "maximum_jitter_ns": anchor_jitter,
        "jitter_limit_ns": tolerance_ns,
    }


def _verified_frame_matches(
    tx_frames: list[Any], rx_frames: list[Any]
) -> tuple[list[tuple[Any, Any]], dict[tuple[Path, Path], str], dict[str, Any] | None]:
    """Match decoded anchors, then extend only with their measured time offset."""

    anchors = _match_by_packet_sequence(tx_frames, rx_frames)
    methods = {
        (tx.path, rx.path): "packet_sequence" for tx, rx in anchors
    }
    if not anchors:
        return [], methods, None
    used_tx = {tx.path for tx, _ in anchors}
    used_rx = {rx.path for _, rx in anchors}
    remaining_tx = [frame for frame in tx_frames if frame.path not in used_tx]
    remaining_rx = [frame for frame in rx_frames if frame.path not in used_rx]
    extended, detail = _match_by_anchored_radio_time(
        remaining_tx, remaining_rx, anchors
    )
    if detail and detail.get("accepted"):
        for tx, rx in extended:
            methods[(tx.path, rx.path)] = "packet_sequence_anchored_radio_time"
    else:
        extended = []
    matches = anchors + extended
    matches.sort(
        key=lambda pair: (
            int(pair[0].identity.get("radio_time_ns", 0)),
            str(pair[0].path),
        )
    )
    return matches, methods, detail


def _load_bit_bytes(frame: Any, artifact: str) -> np.ndarray | None:
    raw = frame.load_bytes(artifact, required=False)
    if raw is None:
        return None
    values = np.frombuffer(raw, dtype=np.uint8)
    if artifact == "rx_hard_bits" or artifact.startswith("tx_"):
        return values
    return np.unpackbits(values, bitorder="big")


def _expected_user_coded_bits(tx_frame: Any, coded_size: int) -> int:
    """Use the same packet population as LLR BER, retaining missing user bits.

    Control announcements can share a frame with user data. Counting their
    bits only in the denominator produced a false low-coverage failure.
    Malformed or absent packet maps keep the conservative full-bit count.
    """
    packets = tx_frame.metadata.get("tx_packets")
    if not isinstance(packets, list) or not packets:
        return coded_size
    total = 0
    end = 0
    for packet in packets:
        try:
            offset, count = int(packet["coded_bit_offset"]), int(packet["coded_bit_count"])
            if offset != end or count < 0 or offset + count > coded_size:
                return coded_size
            end = offset + count
            if schema.is_user_payload_packet_flags(packet.get("flags")):
                total += count
        except (KeyError, TypeError, ValueError):
            return coded_size
    return total if end == coded_size else coded_size


def _coded_bits_from_llr(tx_frame: Any, rx_frame: Any) -> tuple[np.ndarray, np.ndarray] | None:
    """Align packet coded bits with the receiver's packet-ordered LLR stream.

    ``qpsk_offset``/``qpsk_count`` describe the legacy QPSK resource stream.
    Power-Control packets deliberately record ``qpsk_count == 0`` because their
    coded bits occupy a variable number of QPSK/QAM/APSK resource elements.
    LLRs, however, are always emitted in bit order as 256 control bits followed
    by ``coded_bit_count`` payload bits.  Align in that invariant bit domain.
    """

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
    llr_packet_offset = 0
    for packet in packets:
        if not isinstance(packet, dict):
            break
        try:
            coded_offset = int(packet["coded_bit_offset"])
            coded_count = int(packet["coded_bit_count"])
        except (KeyError, TypeError, ValueError):
            break
        llr_start = llr_packet_offset + PACKET_CONTROL_BITS
        llr_packet_offset = llr_start + coded_count
        if (
            coded_count < 0
            or coded_offset < 0
            or coded_offset + coded_count > tx_coded.size
            or llr_start < 0
            or llr_start + coded_count > llr_values.size
        ):
            # A truncated/malformed packet makes all following sequential LLR
            # offsets ambiguous.  Keep only complete packets before it.
            break
        if coded_count == 0:
            continue
        if not schema.is_user_payload_packet_flags(packet.get("flags")):
            continue
        references.append(tx_coded[coded_offset : coded_offset + coded_count])
        received.append((llr_values[llr_start : llr_start + coded_count] < 0).astype(np.uint8))
    if not references:
        return None
    return np.concatenate(references), np.concatenate(received)


def _qpsk_ser_from_coded_bits(
    reference_bits: np.ndarray, received_bits: np.ndarray
) -> tuple[int, int]:
    """Return QPSK symbol errors from aligned coded-bit hard decisions."""

    count = min(int(reference_bits.size), int(received_bits.size))
    count -= count % 2
    if count == 0:
        return 0, 0
    reference = np.asarray(reference_bits[:count], dtype=np.uint8).reshape(-1, 2)
    received = np.asarray(received_bits[:count], dtype=np.uint8).reshape(-1, 2)
    errors = int(np.count_nonzero(np.any(reference != received, axis=1)))
    return errors, int(reference.shape[0])


def _nearest_constellation_labels(
    samples: np.ndarray, alphabet: np.ndarray
) -> np.ndarray:
    values = np.asarray(samples).reshape(-1)
    points = np.asarray(alphabet).reshape(-1)
    labels = np.empty(values.size, dtype=np.intp)
    if values.size == 0 or points.size == 0:
        return labels
    complex_bytes = np.dtype(np.result_type(values.dtype, points.dtype)).itemsize
    distance_bytes = np.dtype(np.float64).itemsize
    bytes_per_row = max(1, points.size * (complex_bytes + distance_bytes))
    chunk_rows = max(1, _NEAREST_NEIGHBOR_WORKING_SET_BYTES // bytes_per_row)
    for start in range(0, values.size, chunk_rows):
        stop = min(values.size, start + chunk_rows)
        labels[start:stop] = np.argmin(
            np.abs(values[start:stop, None] - points[None, :]), axis=1
        )
    return labels


def _payload_grid_metrics(tx_frame: Any, rx_frame: Any) -> dict[str, Any]:
    """Return EVM and modulation-aware SER for one verified TX/RX frame."""

    tx_grid = np.asarray(
        tx_frame.load_npy("tx_symbol_grid", mmap_mode=None, required=True)
    )
    resource = np.asarray(
        tx_frame.load_npy("tx_resource_type", mmap_mode=None, required=True)
    )
    rx_grid = np.asarray(
        rx_frame.load_npy("rx_equalized_grid", mmap_mode=None, required=True)
    )
    if tx_grid.shape != resource.shape or tx_grid.shape != rx_grid.shape:
        raise ValueError(
            f"TX/RX grid shape mismatch: tx={tx_grid.shape}, "
            f"map={resource.shape}, rx={rx_grid.shape}"
        )
    mask = (
        (resource == schema.RESOURCE_TYPE_PAYLOAD)
        & np.isfinite(tx_grid.real)
        & np.isfinite(tx_grid.imag)
        & np.isfinite(rx_grid.real)
        & np.isfinite(rx_grid.imag)
        & (np.abs(tx_grid) > 1.0e-8)
    )
    if not np.any(mask):
        raise ValueError("matched frame has no finite, populated payload resource elements")

    subcarrier_grid = np.broadcast_to(
        np.arange(tx_grid.shape[0])[:, None], tx_grid.shape
    )
    reference = tx_grid[mask]
    received = rx_grid[mask]
    subcarriers = subcarrier_grid[mask]
    names_by_subcarrier = _constellation_names_for_subcarriers(
        tx_frame, tx_grid.shape[0]
    )
    plan = tx_frame.metadata.get("power_control", {})
    raw_powers = plan.get("power_linear") if isinstance(plan, dict) else None
    if (
        isinstance(raw_powers, list)
        and len(raw_powers) == tx_grid.shape[0]
    ):
        powers_by_subcarrier = np.asarray(raw_powers, dtype=np.float64)
    else:
        powers_by_subcarrier = np.ones(tx_grid.shape[0], dtype=np.float64)

    symbol_errors = 0
    symbol_count = 0
    unknown_symbols = 0
    labels = names_by_subcarrier[subcarriers]
    powers = powers_by_subcarrier[subcarriers]
    for raw_name in np.unique(labels):
        name = str(raw_name)
        named = labels == raw_name
        if name not in CONSTELLATION_POINTS:
            unknown_symbols += int(np.count_nonzero(named))
            continue
        for power in np.unique(powers[named]):
            selected = named & (powers == power)
            if not math.isfinite(float(power)) or float(power) <= 0.0:
                unknown_symbols += int(np.count_nonzero(selected))
                continue
            alphabet = CONSTELLATION_POINTS[name] * math.sqrt(float(power))
            tx_labels = _nearest_constellation_labels(reference[selected], alphabet)
            rx_labels = _nearest_constellation_labels(received[selected], alphabet)

            # Packet marker/mini-header RE are unit-power QPSK even when the
            # data plan uses a higher-order alphabet. tx_resource_type cannot
            # distinguish them, so identify them from their recorded TX point.
            nearest_tx = alphabet[tx_labels]
            spacing = float(
                np.min(
                    np.abs(alphabet[:, None] - alphabet[None, :])
                    + np.eye(alphabet.size) * 1.0e9
                )
            )
            on_plan = np.abs(reference[selected] - nearest_tx) <= 1.0e-3 * spacing
            if np.any(on_plan):
                symbol_errors += int(
                    np.count_nonzero(tx_labels[on_plan] != rx_labels[on_plan])
                )
                symbol_count += int(np.count_nonzero(on_plan))
            if np.any(~on_plan):
                qpsk = CONSTELLATION_POINTS["QPSK"]
                control_ref = reference[selected][~on_plan]
                control_rx = received[selected][~on_plan]
                control_tx_labels = _nearest_constellation_labels(control_ref, qpsk)
                control_rx_labels = _nearest_constellation_labels(control_rx, qpsk)
                control_distance = np.abs(control_ref - qpsk[control_tx_labels])
                qpsk_spacing = float(
                    np.min(
                        np.abs(qpsk[:, None] - qpsk[None, :])
                        + np.eye(qpsk.size) * 1.0e9
                    )
                )
                valid_control = control_distance <= 1.0e-3 * qpsk_spacing
                symbol_errors += int(
                    np.count_nonzero(
                        control_tx_labels[valid_control]
                        != control_rx_labels[valid_control]
                    )
                )
                symbol_count += int(np.count_nonzero(valid_control))
                unknown_symbols += int(np.count_nonzero(~valid_control))

    evm = error_vector_magnitude(reference, received)
    return {
        "reference": reference,
        "received": received,
        "evm": evm,
        "symbol_errors": symbol_errors,
        "symbols": symbol_count,
        "unknown_symbols": unknown_symbols,
        "ser": None if symbol_count == 0 else symbol_errors / symbol_count,
    }


def _packet_payload_pairs(
    tx_frame: Any, rx_frame: Any
) -> list[tuple[int, bytes, bytes]]:
    """Return decoded payload slices joined by protocol packet sequence."""

    tx_payload = tx_frame.load_bytes("tx_payload", required=False)
    rx_payload = rx_frame.load_bytes("decoded_payload", required=False)
    if tx_payload is None or rx_payload is None:
        return []

    def ranges(frame: Any, field: str, payload_size: int) -> dict[int, tuple[int, int]]:
        result: dict[int, tuple[int, int]] = {}
        packets = frame.metadata.get(field, [])
        if not isinstance(packets, list):
            return result
        for packet in packets:
            if not isinstance(packet, dict):
                continue
            if not schema.is_user_payload_packet_flags(packet.get("flags")):
                continue
            try:
                sequence = int(packet["packet_sequence"]) & 0xFFFF
                offset = int(packet["payload_offset"])
                size = int(packet["payload_size"])
            except (KeyError, TypeError, ValueError):
                continue
            if offset >= 0 and size >= 0 and offset + size <= payload_size:
                result.setdefault(sequence, (offset, size))
        return result

    tx_ranges = ranges(tx_frame, "tx_packets", len(tx_payload))
    rx_ranges = ranges(rx_frame, "rx_packets", len(rx_payload))
    pairs: list[tuple[int, bytes, bytes]] = []
    for sequence in sorted(set(tx_ranges) & set(rx_ranges)):
        tx_offset, tx_size = tx_ranges[sequence]
        rx_offset, rx_size = rx_ranges[sequence]
        pairs.append(
            (
                sequence,
                tx_payload[tx_offset : tx_offset + tx_size],
                rx_payload[rx_offset : rx_offset + rx_size],
            )
        )
    return pairs


def _aggregate_link_metrics(
    direction: str,
    tx_frames: list[Any],
    rx_frames: list[Any],
    backend_by_frame: dict[Path, str],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    # Ground-truth performance metrics require evidence that both captures
    # describe the same transmitted data. A decoded packet sequence is the
    # anchor. Its measured radio-time offset may then extend the match to frames
    # whose packets failed decoding; unanchored time/cadence remains diagnostic.
    payload_tx_frames = [
        frame for frame in tx_frames if _has_user_payload(frame, "tx_packets")
    ]
    matches, pair_methods, anchored_alignment = _verified_frame_matches(
        payload_tx_frames, rx_frames
    )
    matching_key = None
    if matches:
        matching_key = (
            "packet_sequence+anchored_radio_time"
            if any(value == "packet_sequence_anchored_radio_time" for value in pair_methods.values())
            else "packet_sequence"
        )

    # Keep time alignment as troubleshooting evidence only. In particular,
    # frame_stride > 1 can produce two perfectly periodic but disjoint packet
    # sequences that must not be treated as ground truth.
    diagnostic_pairs, timestamp_alignment = _match_by_radio_time(
        tx_frames, rx_frames, backend_by_frame
    )
    diagnostic_time_aligned_frames = (
        len(diagnostic_pairs)
        if bool(timestamp_alignment and timestamp_alignment.get("accepted"))
        else 0
    )
    rows: list[dict[str, Any]] = []
    evm_error_energy = 0.0
    evm_reference_energy = 0.0
    symbol_errors = symbol_count = 0
    coded_bit_errors = coded_bit_count = 0
    expected_coded_bit_count = 0
    block_errors = block_count = 0
    information_bit_errors = information_bit_count = 0
    packet_errors = packet_count = 0
    delivered_packet_count = packet_comparison_count = lost_packet_count = 0
    metric_errors: list[str] = []
    ser_sources: set[str] = set()
    for tx, rx in matches:
        pair_method = pair_methods.get((tx.path, rx.path), matching_key)
        common_sequences = sorted(
            _packet_sequences(tx, "tx_packets")
            & _packet_sequences(rx, "rx_packets")
        )
        row: dict[str, Any] = {
            "direction": direction,
            "matching_key": pair_method,
            "air_frame_seq": tx.identity.get("air_frame_seq"),
            "tx_frame": str(tx.path),
            "rx_frame": str(rx.path),
            "matched_packet_sequences": ";".join(str(value) for value in common_sequences),
            "matched_packets": len(common_sequences),
            "ground_truth_valid": pair_method in {
                "packet_sequence",
                "packet_sequence_anchored_radio_time",
            },
        }
        try:
            grid_metrics = _payload_grid_metrics(tx, rx)
            evm = grid_metrics["evm"]
            evm_error_energy += evm.numerator
            evm_reference_energy += evm.denominator
            symbol_errors += int(grid_metrics["symbol_errors"])
            symbol_count += int(grid_metrics["symbols"])
            row.update(
                {
                    "payload_symbols": int(grid_metrics["symbols"]),
                    "symbol_errors": int(grid_metrics["symbol_errors"]),
                    "unknown_modulation_symbols": int(grid_metrics["unknown_symbols"]),
                    "ser": grid_metrics["ser"],
                    "ser_source": "recorded_constellation_nearest_neighbor",
                    "evm_rms": evm.rate,
                    "evm_db": evm.evm_db,
                }
            )
            ser_sources.add("recorded_constellation_nearest_neighbor")
        except Exception as exc:
            row["symbol_metric_error"] = str(exc)

        tx_coded = _load_bit_bytes(tx, "tx_coded_bits")
        rx_hard = _load_bit_bytes(rx, "rx_hard_bits")
        if tx_coded is not None:
            expected_coded_bit_count += (
                _expected_user_coded_bits(tx, int(tx_coded.size))
                if rx_hard is None else int(tx_coded.size))
        coded_source = "rx_hard_bits"
        if tx_coded is not None and rx_hard is None:
            aligned = _coded_bits_from_llr(tx, rx)
            if aligned is not None:
                tx_coded, rx_hard = aligned
                coded_source = "hard decisions derived from payload-resource LLR"
        if tx_coded is not None and rx_hard is not None:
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
                modulation = tx.metadata.get("waveform", {}).get("modulation")
                if "ser" not in row and modulation in {None, "QPSK"}:
                    current_symbol_errors, current_symbols = _qpsk_ser_from_coded_bits(
                        tx_coded[:count], rx_hard[:count]
                    )
                    if current_symbols:
                        symbol_errors += current_symbol_errors
                        symbol_count += current_symbols
                        row.update(
                            {
                                "payload_symbols": current_symbols,
                                "symbol_errors": current_symbol_errors,
                                "ser": current_symbol_errors / current_symbols,
                                "ser_source": "coded_bit_pairs_from_llr",
                                "symbol_grid_metric_error": row.pop(
                                    "symbol_metric_error", None
                                ),
                            }
                        )
                        ser_sources.add("coded_bit_pairs_from_llr")
                elif "ser" not in row:
                    row["symbol_metric_error"] = (
                        "adaptive modulation SER requires matched TX/RX symbol grids; "
                        "coded-bit pairs are not modulation symbols"
                    )

        tx_sequences = _packet_sequences(tx, "tx_packets")
        rx_sequences = _packet_sequences(rx, "rx_packets")
        delivered_sequences = tx_sequences & rx_sequences
        lost_sequences = tx_sequences - rx_sequences
        packet_count += len(tx_sequences)
        delivered_packet_count += len(delivered_sequences)
        lost_packet_count += len(lost_sequences)
        packet_errors += len(lost_sequences)
        row_packet_errors = len(lost_sequences)
        row_information_errors = 0
        row_information_bits = 0
        packet_payloads = _packet_payload_pairs(tx, rx)
        for sequence, tx_payload, decoded in packet_payloads:
            packet_comparison_count += 1
            different = tx_payload != decoded
            packet_errors += int(different)
            row_packet_errors += int(different)
            tx_payload_bits = np.unpackbits(np.frombuffer(tx_payload, dtype=np.uint8), bitorder="big")
            decoded_bits = np.unpackbits(np.frombuffer(decoded, dtype=np.uint8), bitorder="big")
            count = min(tx_payload_bits.size, decoded_bits.size)
            errors = int(np.count_nonzero(tx_payload_bits[:count] != decoded_bits[:count]))
            errors += abs(int(tx_payload_bits.size) - int(decoded_bits.size))
            denominator = max(int(tx_payload_bits.size), int(decoded_bits.size))
            information_bit_errors += errors
            information_bit_count += denominator
            row_information_errors += errors
            row_information_bits += denominator
        if tx_sequences:
            row.update(
                {
                    "packets": len(tx_sequences),
                    "delivered_packets": len(delivered_sequences),
                    "lost_packets": len(lost_sequences),
                    "payload_compared_packets": len(packet_payloads),
                    "packet_errors": row_packet_errors,
                    "per": row_packet_errors / len(tx_sequences),
                    "information_bits": row_information_bits,
                    "information_bit_errors": row_information_errors,
                    "information_ber": (
                        None if row_information_bits == 0
                        else row_information_errors / row_information_bits
                    ),
                }
            )
        rows.append(row)

    if not matches:
        metric_errors.append(
            "TX/RX 沒有共同 packet_sequence；radio_time_ns 與 air_frame_seq 只供診斷，"
            "未以資料夾順序猜測，因此 ground-truth BER/BLER/PER/SER/EVM 不可用。"
        )
    elif information_bit_count == 0:
        metric_errors.append(
            "幀已可靠配對，但 RX Dataset 沒有 decoded_payload/rx_packets；"
            "SER、coded BER、EVM 與封包遺失率仍可計算，資訊 BER 不可用。"
        )
    result: dict[str, Any] = {
        "tx_frames": len(tx_frames),
        "effective_payload_tx_frames": len(payload_tx_frames),
        "rx_frames": len(rx_frames),
        "matched_frames": len(matches),
        "matched_frame_coverage": (
            None
            if not payload_tx_frames
            else len(matches) / len(payload_tx_frames)
        ),
        "matched_packets": sum(
            len(
                _packet_sequences(tx, "tx_packets")
                & _packet_sequences(rx, "rx_packets")
            )
            for tx, rx in matches
        ),
        "ground_truth_valid": bool(matches),
        "ground_truth_requirement": "packet_sequence or packet-sequence-anchored radio_time_ns",
        "time_aligned_frames": diagnostic_time_aligned_frames,
        "diagnostic_time_aligned_frames": diagnostic_time_aligned_frames,
        "diagnostic_time_alignment_only": True,
        "matching_key": matching_key,
        "timestamp_alignment": timestamp_alignment,
        "anchored_timestamp_alignment": anchored_alignment,
        "ser": None if symbol_count == 0 else symbol_errors / symbol_count,
        "ser_source": "+".join(sorted(ser_sources)) if ser_sources else None,
        "symbol_errors": symbol_errors,
        "symbols": symbol_count,
        "evm_rms": None,
        "evm_db": None,
        "coded_ber": None if coded_bit_count == 0 else coded_bit_errors / coded_bit_count,
        "coded_bit_errors": coded_bit_errors,
        "coded_bits": coded_bit_count,
        "expected_coded_bits": expected_coded_bit_count,
        "coded_ber_coverage": (
            None
            if expected_coded_bit_count == 0
            else coded_bit_count / expected_coded_bit_count
        ),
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
        "delivered_packets": delivered_packet_count,
        "lost_packets": lost_packet_count,
        "payload_compared_packets": packet_comparison_count,
        "information_ber_coverage": (
            None if packet_count == 0 else packet_comparison_count / packet_count
        ),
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
        dd_qpsk_frames = 0
        dd_skipped_non_qpsk_frames = 0
        for frame in frames:
            for artifact in ("llr", "llr_i16"):
                values = frame.load_npy(artifact, mmap_mode=None, required=False)
                if values is not None:
                    array = np.asarray(values)
                    llr_values += int(array.size)
                    finite_llr = finite_llr and bool(np.isfinite(array).all())
                    break
            payload = frame.load_bytes("decoded_payload", required=False)
            decoded_bytes += 0 if payload is None else len(payload)
            equalized = frame.load_npy("rx_equalized_grid", mmap_mode=None, required=False)
            if equalized is not None and resource_map is not None:
                waveform = frame.metadata.get("waveform", {})
                modulation = waveform.get("modulation") if isinstance(waveform, dict) else None
                power_control = frame.metadata.get("power_control")
                if modulation not in {None, "QPSK"} or isinstance(power_control, dict):
                    dd_skipped_non_qpsk_frames += 1
                else:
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
                            dd_qpsk_frames += 1
                            level = np.float32(1.0 / math.sqrt(2.0))
                            ideal = (
                                np.where(values.real < 0.0, -level, level)
                                + 1j * np.where(values.imag < 0.0, -level, level)
                            )
                            dd_error_energy += float(
                                np.vdot(values - ideal, values - ideal).real
                            )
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
            "decision_directed_qpsk_frames": dd_qpsk_frames,
            "decision_directed_skipped_non_qpsk_frames": dd_skipped_non_qpsk_frames,
            "decision_directed_note": (
                "legacy QPSK frames only; adaptive QAM/APSK frames are skipped because a QPSK decision metric is invalid; does not replace ground-truth SER/BER"
            ),
            "replay_compared_frames": replay_ok + replay_failed,
            "replay_allclose_frames": replay_ok,
            "replay_failed_frames": replay_failed,
            "replay_max_abs_error": replay_max_abs if replay_rows else None,
            "replay_max_rms_error": replay_max_rms if replay_rows else None,
        }
    return result, replay_rows


def _constellation_metric_text(link: dict[str, Any]) -> str:
    """Return the ground-truth metrics displayed on a constellation plot."""

    def rate(name: str) -> str:
        value = link.get(name)
        return "N/A" if value is None else f"{float(value):.6f} ({float(value):.2%})"

    evm = link.get("evm_db")
    evm_text = "N/A" if evm is None else f"{float(evm):.3f} dB"
    coverage = link.get("information_ber_coverage")
    coverage_text = "N/A" if coverage is None else f"{float(coverage):.2%}"
    coded_coverage = link.get("coded_ber_coverage")
    coded_coverage_text = (
        "N/A" if coded_coverage is None else f"{float(coded_coverage):.2%}"
    )
    return "\n".join(
        (
            f"Coded BER: {rate('coded_ber')}",
            f"Coded BER coverage: {coded_coverage_text}",
            f"Payload BER: {rate('information_ber')}",
            f"SER: {rate('ser')}",
            f"PER: {rate('per')}",
            f"Payload BER coverage: {coverage_text}",
            f"EVM: {evm_text}",
            f"Matched frames: {int(link.get('matched_frames', 0) or 0)}",
        )
    )


def _constellation_names_for_subcarriers(
    frame: Any,
    subcarrier_count: int,
    fallback: np.ndarray | None = None,
) -> np.ndarray:
    metadata = frame.metadata if isinstance(frame.metadata, dict) else {}
    plan = metadata.get("power_control")
    if isinstance(plan, dict):
        names = plan.get("constellation_names")
        if (
            isinstance(names, list)
            and len(names) == subcarrier_count
            and all(isinstance(name, str) for name in names)
        ):
            return np.asarray(names, dtype=object)
        ids = plan.get("constellation_ids")
        if isinstance(ids, list) and len(ids) == subcarrier_count:
            mapped = [schema.CONSTELLATION_NAMES.get(item) for item in ids]
            if all(isinstance(name, str) for name in mapped):
                return np.asarray(mapped, dtype=object)

    if fallback is not None and fallback.shape == (subcarrier_count,):
        return fallback

    waveform = metadata.get("waveform")
    modulation = waveform.get("modulation") if isinstance(waveform, dict) else None
    if isinstance(modulation, str) and modulation != "per_subcarrier":
        return np.full(subcarrier_count, modulation, dtype=object)
    return np.full(subcarrier_count, UNKNOWN_CONSTELLATION_LABEL, dtype=object)


def _tx_plot_context(frames: list[Any]) -> list[tuple[np.ndarray | None, np.ndarray | None]]:
    context: list[tuple[np.ndarray | None, np.ndarray | None]] = []
    for frame in frames:
        value = frame.load_npy("tx_resource_type", mmap_mode=None, required=False)
        resource_map = None if value is None else np.asarray(value)
        subcarrier_count = (
            int(resource_map.shape[0])
            if resource_map is not None and resource_map.ndim == 2
            else int(frame.metadata.get("ofdm", {}).get("fft_size", 0) or 0)
        )
        names = (
            None
            if subcarrier_count <= 0
            else _constellation_names_for_subcarriers(frame, subcarrier_count)
        )
        context.append((resource_map, names))
    return context


def _matching_tx_context(
    context: list[tuple[np.ndarray | None, np.ndarray | None]],
    frame_index: int,
    grid_shape: tuple[int, ...],
) -> tuple[np.ndarray | None, np.ndarray | None]:
    candidates = context[frame_index : frame_index + 1] + context
    for resource_map, names in candidates:
        if resource_map is not None and resource_map.shape == grid_shape:
            return resource_map, names
    return None, None


def _uniform_positions(size: int, count: int) -> np.ndarray:
    """Return deterministic positions spread across the complete input range."""
    if size <= 0 or count <= 0:
        return np.asarray([], dtype=np.int64)
    count = min(size, count)
    if count == 1:
        return np.asarray([(size - 1) // 2], dtype=np.int64)
    return np.rint(np.linspace(0, size - 1, count)).astype(np.int64)


def _constellation_plot_frame_stratum(frame: Any) -> tuple[Any, ...]:
    metadata = frame.metadata if isinstance(frame.metadata, dict) else {}
    plan = metadata.get("power_control")
    if isinstance(plan, dict):
        raw_names = plan.get("constellation_names")
        names = (
            tuple(dict.fromkeys(str(name) for name in raw_names))
            if isinstance(raw_names, list)
            else ()
        )
        return ("power_control", str(plan.get("plan_id")), names)
    waveform = metadata.get("waveform")
    modulation = waveform.get("modulation") if isinstance(waveform, dict) else None
    return ("waveform", str(modulation or "unknown"))


def _constellation_plot_frame_indices(
    frames: list[Any], maximum_points: int
) -> np.ndarray:
    """Select plan strata and uniformly distributed frames over the recording."""
    frame_budget = min(
        len(frames), max(0, maximum_points), MAX_CONSTELLATION_PLOT_FRAME_STRATA
    )
    if frame_budget <= 0:
        return np.asarray([], dtype=np.int64)

    indices_by_stratum: dict[tuple[Any, ...], list[int]] = defaultdict(list)
    for frame_index, frame in enumerate(frames):
        indices_by_stratum[_constellation_plot_frame_stratum(frame)].append(frame_index)
    representatives = [
        indices[int(_uniform_positions(len(indices), 1)[0])]
        for indices in indices_by_stratum.values()
    ]
    if len(representatives) > frame_budget:
        positions = _uniform_positions(len(representatives), frame_budget)
        return np.asarray(
            sorted(representatives[int(position)] for position in positions),
            dtype=np.int64,
        )

    selected = set(representatives)
    remaining = frame_budget - len(selected)
    if remaining:
        available = [index for index in range(len(frames)) if index not in selected]
        positions = _uniform_positions(len(available), remaining)
        selected.update(available[int(position)] for position in positions)
    return np.asarray(sorted(selected), dtype=np.int64)


def _stratified_constellation_indices(
    labels: np.ndarray, maximum_points: int, *, phase: int = 0
) -> np.ndarray:
    """Balance label coverage, then sample uniformly within each label."""
    label_count = int(labels.size)
    if maximum_points <= 0 or label_count == 0:
        return np.asarray([], dtype=np.int64)
    if label_count <= maximum_points:
        return np.arange(label_count, dtype=np.int64)

    ordered_labels = _ordered_constellation_labels(labels)
    if ordered_labels:
        offset = phase % len(ordered_labels)
        ordered_labels = ordered_labels[offset:] + ordered_labels[:offset]
    base, extra = divmod(maximum_points, max(1, len(ordered_labels)))
    selected: set[int] = set()
    for label_index, label in enumerate(ordered_labels):
        candidates = np.flatnonzero(labels == label)
        quota = min(int(candidates.size), base + (label_index < extra))
        positions = _uniform_positions(int(candidates.size), quota)
        selected.update(int(candidates[int(position)]) for position in positions)

    remaining = maximum_points - len(selected)
    if remaining:
        candidates = [index for index in range(label_count) if index not in selected]
        positions = _uniform_positions(len(candidates), remaining)
        selected.update(candidates[int(position)] for position in positions)
    return np.asarray(sorted(selected), dtype=np.int64)


def _collect_constellation_plot_data(
    frames: list[Any],
    artifact_name: str,
    tx_context: list[tuple[np.ndarray | None, np.ndarray | None]],
    maximum_points: int,
    *,
    payload_only: bool,
    transmitter_role: bool,
    matched_tx_by_rx: dict[Path, Any] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    point_chunks: list[np.ndarray] = []
    label_chunks: list[np.ndarray] = []
    frame_indices = _constellation_plot_frame_indices(frames, maximum_points)
    if not frame_indices.size:
        return (
            np.asarray([], dtype=np.complex64),
            np.asarray([], dtype=object),
        )
    points_per_frame, extra_points = divmod(maximum_points, len(frame_indices))
    extra_positions = set(
        int(position)
        for position in _uniform_positions(len(frame_indices), extra_points)
    )
    for selected_position, frame_index_value in enumerate(frame_indices):
        frame_index = int(frame_index_value)
        frame = frames[frame_index]
        frame_point_budget = points_per_frame + (selected_position in extra_positions)
        value = frame.load_npy(artifact_name, mmap_mode=None, required=False)
        if value is None:
            continue
        grid = np.asarray(value)
        if grid.ndim != 2:
            continue

        if transmitter_role:
            resource_value = frame.load_npy(
                "tx_resource_type", mmap_mode=None, required=False
            )
            resource_map = None if resource_value is None else np.asarray(resource_value)
            fallback_names = None
        elif matched_tx_by_rx is not None:
            matched_tx = matched_tx_by_rx.get(frame.path)
            if matched_tx is None:
                resource_map = None
                fallback_names = None
            else:
                resource_value = matched_tx.load_npy(
                    "tx_resource_type", mmap_mode=None, required=False
                )
                resource_map = (
                    None if resource_value is None else np.asarray(resource_value)
                )
                fallback_names = _constellation_names_for_subcarriers(
                    matched_tx, grid.shape[0]
                )
        else:
            resource_map, fallback_names = _matching_tx_context(
                tx_context, frame_index, grid.shape
            )
        if resource_map is not None and resource_map.shape != grid.shape:
            resource_map = None

        finite = np.isfinite(grid.real) & np.isfinite(grid.imag)
        if payload_only:
            if resource_map is None:
                continue
            finite &= resource_map == schema.RESOURCE_TYPE_PAYLOAD
            finite &= np.abs(grid) > 1.0e-8

        names = _constellation_names_for_subcarriers(
            frame, grid.shape[0], fallback=fallback_names
        )
        label_grid = np.broadcast_to(names[:, np.newaxis], grid.shape)
        flat_points = grid[finite]
        flat_labels = np.asarray(label_grid[finite], dtype=object)
        if not payload_only and resource_map is not None:
            payload_flags = resource_map[finite] == schema.RESOURCE_TYPE_PAYLOAD
            flat_labels = np.where(
                payload_flags, flat_labels, NON_PAYLOAD_LABEL
            ).astype(object, copy=False)

        selected = _stratified_constellation_indices(
            flat_labels, frame_point_budget, phase=selected_position
        )
        flat_points = flat_points[selected]
        flat_labels = flat_labels[selected]
        if flat_points.size:
            point_chunks.append(flat_points)
            label_chunks.append(flat_labels)

    if not point_chunks:
        return (
            np.asarray([], dtype=np.complex64),
            np.asarray([], dtype=object),
        )
    return np.concatenate(point_chunks), np.concatenate(label_chunks)


def _ordered_constellation_labels(labels: np.ndarray) -> list[str]:
    present = {str(label) for label in labels.tolist()}
    ordered = [name for name in CONSTELLATION_COLORS if name in present]
    ordered.extend(
        sorted(
            present.difference(CONSTELLATION_COLORS).difference({NON_PAYLOAD_LABEL})
        )
    )
    if NON_PAYLOAD_LABEL in present:
        ordered.append(NON_PAYLOAD_LABEL)
    return ordered


def _plot_constellations(
    output: Path,
    frames_by_role: dict[str, list[Any]],
    link_reports: dict[str, Any],
    maximum_points: int,
    *,
    open_plots: bool,
) -> list[str]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    created: list[str] = []
    matched_tx_by_rx: dict[Path, Any] = {}
    for _, tx_role, rx_role in LINKS:
        verified, _, _ = _verified_frame_matches(
            frames_by_role.get(tx_role, []), frames_by_role.get(rx_role, [])
        )
        matched_tx_by_rx.update({rx.path: tx for tx, rx in verified})
    for role, direction, tx_role, artifact_name, stage_label in COMMUNICATION_PLOT_ROLES:
        role_frames = frames_by_role.get(role, [])
        if not role_frames:
            continue
        tx_context = _tx_plot_context(frames_by_role.get(tx_role, []))
        transmitter_role = role == tx_role

        for payload_only in (False, True):
            points, labels = _collect_constellation_plot_data(
                role_frames,
                artifact_name,
                tx_context,
                maximum_points,
                payload_only=payload_only,
                transmitter_role=transmitter_role,
                matched_tx_by_rx=matched_tx_by_rx,
            )
            if not points.size:
                if payload_only:
                    live_message(
                        f"{role} lacks a compatible TX resource map; "
                        "payload-only constellation plot was skipped",
                        level="ERROR",
                    )
                continue
            fig, ax = plt.subplots(figsize=(7, 7), constrained_layout=True)
            unknown_colors = iter(plt.get_cmap("tab20").colors)
            for constellation in _ordered_constellation_labels(labels):
                selected = labels == constellation
                color = CONSTELLATION_COLORS.get(constellation)
                if constellation == NON_PAYLOAD_LABEL:
                    color = "#7f7f7f"
                elif color is None:
                    color = next(unknown_colors, "#17becf")
                count = int(np.count_nonzero(selected))
                ax.scatter(
                    points.real[selected],
                    points.imag[selected],
                    s=2,
                    alpha=0.14 if constellation == NON_PAYLOAD_LABEL else 0.35,
                    color=color,
                    label=f"{constellation} ({count} sampled RE)",
                    rasterized=True,
                    zorder=1 if constellation == NON_PAYLOAD_LABEL else 2,
                )
            ax.axhline(0.0, color="0.7", linewidth=0.7)
            ax.axvline(0.0, color="0.7", linewidth=0.7)
            ax.set_aspect("equal", adjustable="datalim")
            ax.set_xlabel("In-phase")
            ax.set_ylabel("Quadrature")
            label = "payload-only" if payload_only else "all recorded RE"
            ax.set_title(
                f"{role}: {stage_label} {label}\n"
                f"full-recording stratified sample ({points.size} RE)"
            )
            ax.text(
                0.02,
                0.98,
                _constellation_metric_text(link_reports.get(direction, {})),
                transform=ax.transAxes,
                ha="left",
                va="top",
                fontsize=9,
                family="monospace",
                bbox={
                    "boxstyle": "round,pad=0.4",
                    "facecolor": "white",
                    "edgecolor": "0.5",
                    "alpha": 0.88,
                },
            )
            ax.legend(
                title="Color = selected constellation / RE type",
                loc="upper right",
                fontsize=8,
                title_fontsize=8,
                markerscale=3,
                framealpha=0.9,
            )
            ax.grid(True, alpha=0.2)
            suffix = "payload_only" if payload_only else "all_re"
            path = output / f"constellation_{role}_{suffix}.png"
            fig.savefig(path, dpi=160)
            plt.close(fig)
            created.append(str(path))
            open_plot(path, enabled=open_plots)
    return created


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    columns = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns or ["direction"])
        writer.writeheader()
        writer.writerows(rows)


def _communication_anomalies(
    datasets: list[dict[str, Any]],
    links: dict[str, Any],
    receiver_report: dict[str, Any],
    *,
    minimum_match_ratio: float,
    maximum_ber: float,
    maximum_ser: float,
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
            continue
        for field in ("frames_dropped_queue_full", "writer_failures", "events_dropped_queue_full"):
            value = int(stats.get(field, 0) or 0)
            if value:
                add("recorder_drop_or_failure", f"{dataset_id} {field}={value}，本次資料不可視為無損紀錄")

    ratio_floor = min(1.0, max(0.0, float(minimum_match_ratio)))
    uplink_settings: dict[str, list[Any]] = {"BS": [], "UE": []}
    for dataset in datasets:
        for side in uplink_settings:
            snapshot = Path(dataset["root"]) / "configs" / f"{side}.yaml"
            if snapshot.is_file():
                config = yaml.safe_load(snapshot.read_text(encoding="utf-8"))
                uplink_settings[side].append(
                    config.get("uplink", {}).get("enabled") if isinstance(config, dict) else None
                )
    uplink_explicitly_disabled = all(
        values and all(value is False for value in values)
        for values in uplink_settings.values()
    )
    for direction, metrics in links.items():
        tx_frames = int(metrics.get("tx_frames", 0))
        rx_frames = int(metrics.get("rx_frames", 0))
        matched = int(metrics.get("matched_frames", 0))
        if direction == "uplink" and tx_frames == 0 and rx_frames == 0 and uplink_explicitly_disabled:
            # A disabled link has unavailable metrics; it is not a failed capture.
            continue
        if tx_frames == 0 or rx_frames == 0:
            add("missing_link_role", f"{direction} 缺少 TX 或 RX 紀錄：TX={tx_frames}, RX={rx_frames}")
            continue
        # Coverage is relative to transmitted ordinary user-payload frames
        # (wire flags 0x00 or 0x04), never control-only frames or min(TX, RX).
        denominator = int(metrics.get("effective_payload_tx_frames", 0))
        ratio = matched / denominator if denominator else 0.0
        if matched == 0:
            add(
                "matched_zero",
                f"{direction} matched=0；停止使用此報告，請檢查 TX/RX packet_sequence",
            )
        elif ratio < ratio_floor:
            add(
                "low_match_ratio",
                f"{direction} 配對比例 {ratio:.1%} 低於門檻 {ratio_floor:.1%} "
                f"({matched}/{denominator})",
            )
        coded_coverage = metrics.get("coded_ber_coverage")
        if coded_coverage is not None and float(coded_coverage) < ratio_floor:
            add(
                "low_coded_ber_coverage",
                f"{direction} coded BER coverage {float(coded_coverage):.1%} "
                f"低於門檻 {ratio_floor:.1%}",
            )
        if not bool(metrics.get("ground_truth_valid")) or not str(
            metrics.get("matching_key") or ""
        ).startswith("packet_sequence"):
            add(
                "unverified_ground_truth",
                f"{direction} 沒有經 packet_sequence 驗證的 TX/RX ground truth；"
                "時間／週期對齊只能用於診斷",
            )
        for field in ("ser", "coded_ber", "information_ber"):
            if metrics.get(field) is None:
                add(
                    "required_metric_unavailable",
                    f"{direction} {field} 無法計算：沒有可驗證的共同資料",
                )
        for field in ("ser", "coded_ber", "bler", "information_ber", "per"):
            value = metrics.get(field)
            if value is not None and (not math.isfinite(float(value)) or not 0.0 <= float(value) <= 1.0):
                add("invalid_rate", f"{direction} {field}={value!r} 不在 [0, 1]")
        for field in ("coded_ber", "information_ber"):
            value = metrics.get(field)
            if value is not None and float(value) > maximum_ber:
                add(
                    "ber_above_limit",
                    f"{direction} {field}={float(value):.6f} 超過門檻 {maximum_ber:.6f}",
                )
        ser = metrics.get("ser")
        if ser is not None and float(ser) > maximum_ser:
            add(
                "ser_above_limit",
                f"{direction} ser={float(ser):.6f} 超過門檻 {maximum_ser:.6f}",
            )
        evm_db = metrics.get("evm_db")
        if evm_db is not None and not math.isfinite(float(evm_db)):
            add("invalid_evm", f"{direction} EVM(dB)={evm_db!r} 不是有限值")

    for role, metrics in receiver_report.items():
        if metrics.get("llr_all_finite") is False:
            add("nonfinite_llr", f"{role} LLR 含 NaN/Inf")
        failed = int(metrics.get("replay_failed_frames", 0) or 0)
        if failed:
            add("iq_replay_failed", f"{role} 有 {failed} 個 IQ Replay frame 不一致")
    return anomalies


def _node_communication_reports(
    frames: dict[str, list[Any]],
    links: dict[str, Any],
    receiver_report: dict[str, Any],
    plots: list[str],
) -> dict[str, dict[str, Any]]:
    return {
        "bs": {
            "analysis": "OpenISAC BS communication performance",
            "roles": {
                schema.ROLE_BS_DOWNLINK_TX: len(frames.get(schema.ROLE_BS_DOWNLINK_TX, [])),
                schema.ROLE_BS_UPLINK_RX: len(frames.get(schema.ROLE_BS_UPLINK_RX, [])),
            },
            "downlink": links["downlink"],
            "uplink": links["uplink"],
            "receiver": receiver_report.get(schema.ROLE_BS_UPLINK_RX),
            "plots": [
                path
                for path in plots
                if schema.ROLE_BS_DOWNLINK_TX in path
                or schema.ROLE_BS_UPLINK_RX in path
            ],
        },
        "ue": {
            "analysis": "OpenISAC UE communication performance",
            "roles": {
                schema.ROLE_UE_DOWNLINK_RX: len(frames.get(schema.ROLE_UE_DOWNLINK_RX, [])),
                schema.ROLE_UE_UPLINK_TX: len(frames.get(schema.ROLE_UE_UPLINK_TX, [])),
            },
            "downlink": links["downlink"],
            "uplink": links["uplink"],
            "receiver": receiver_report.get(schema.ROLE_UE_DOWNLINK_RX),
            "plots": [
                path
                for path in plots
                if schema.ROLE_UE_DOWNLINK_RX in path
                or schema.ROLE_UE_UPLINK_TX in path
            ],
        },
    }


def analyze(
    selected: Path,
    output: Path,
    *,
    plots: bool,
    max_points: int,
    open_plots: bool = False,
    minimum_match_ratio: float = 0.80,
    maximum_ber: float = 0.10,
    maximum_ser: float = 0.10,
) -> dict[str, Any]:
    for name, value in (
        ("minimum_match_ratio", minimum_match_ratio),
        ("maximum_ber", maximum_ber),
        ("maximum_ser", maximum_ser),
    ):
        if not math.isfinite(float(value)) or not 0.0 <= float(value) <= 1.0:
            raise ValueError(f"{name} 必須是 [0, 1] 內的有限值，目前為 {value!r}")
    live_message(f"載入通訊 Dataset：{selected}", level="PROGRESS")
    datasets, _ = _load(selected)
    output.mkdir(parents=True, exist_ok=True)
    frames, backend_by_frame = _frames_by_role(datasets)
    for role, role_frames in sorted(frames.items()):
        live_message(f"{role}: {len(role_frames)} frames", level="INFO")
    link_reports: dict[str, Any] = {}
    metric_rows: list[dict[str, Any]] = []
    for direction, tx_role, rx_role in LINKS:
        live_message(f"計算 {direction} 配對與 ground-truth 指標", level="PROGRESS")
        link_reports[direction], current_rows = _aggregate_link_metrics(
            direction, frames.get(tx_role, []), frames.get(rx_role, []), backend_by_frame
        )
        metric_rows.extend(current_rows)
        current = link_reports[direction]
        live_message(
            f"{direction}: matched_frames={current['matched_frames']} "
            f"matched_coverage={current['matched_frame_coverage']} "
            f"matched_packets={current['matched_packets']} key={current['matching_key']} "
            f"ground_truth_valid={current['ground_truth_valid']} "
            f"SER={current['ser']} coded_BER={current['coded_ber']} "
            f"coded_coverage={current['coded_ber_coverage']} "
            f"payload_BER={current['information_ber']} EVM(dB)={current['evm_db']}",
            level="INFO",
        )
    receiver_report, replay_rows = _receiver_diagnostics(frames)
    plots_created = [] if not plots else _plot_constellations(
        output, frames, link_reports, max_points, open_plots=open_plots
    )
    anomalies = _communication_anomalies(
        datasets,
        link_reports,
        receiver_report,
        minimum_match_ratio=minimum_match_ratio,
        maximum_ber=maximum_ber,
        maximum_ser=maximum_ser,
    )
    node_reports = _node_communication_reports(
        frames, link_reports, receiver_report, plots_created
    )
    health_ok = not any(item["severity"] == "error" for item in anomalies)
    metric_policy = {
        "ground_truth_matching": (
            "a decoded packet_sequence anchors the link; its measured radio_time_ns offset "
            "may match undecoded frames; unanchored time, air_frame_seq, and folder order "
            "never establish ground truth"
        ),
        "maximum_ber": maximum_ber,
        "maximum_ser": maximum_ser,
        "no_order_guessing": True,
        "unavailable_value": None,
    }
    for node_report in node_reports.values():
        node_report["health_ok"] = health_ok
        node_report["anomalies"] = anomalies
        node_report["metric_policy"] = metric_policy

    public_datasets = [{key: value for key, value in item.items() if key != "loader"} for item in datasets]
    report = {
        "analysis": "OpenISAC communication recording",
        "measurement_paths": {
            "downlink": "DL: BS → UE",
            "uplink": "UL: UE → BS",
        },
        "selected_path": str(selected),
        "output_dir": str(output),
        "datasets": public_datasets,
        "role_frame_counts": {role: len(items) for role, items in sorted(frames.items())},
        "links": link_reports,
        "receiver_diagnostics": receiver_report,
        "replay_frames": replay_rows,
        "plots": plots_created,
        "constellation_plot_sampling": {
            "method": "uniform_over_recording_then_balanced_by_constellation",
            "maximum_points_per_plot": max_points,
            "maximum_sampled_frames_per_plot": MAX_CONSTELLATION_PLOT_FRAME_STRATA,
        },
        "node_reports": {
            "bs": str(output / "bs_communication_report.json"),
            "ue": str(output / "ue_communication_report.json"),
        },
        "anomalies": anomalies,
        "health_ok": health_ok,
        "metric_policy": metric_policy,
    }
    write_json(output / "communication_report.json", report)
    write_json(output / "bs_communication_report.json", node_reports["bs"])
    write_json(output / "ue_communication_report.json", node_reports["ue"])
    _write_csv(output / "communication_frame_metrics.csv", metric_rows)
    _write_csv(
        output / "communication_receiver_metrics.csv",
        [{"role": role, **metrics} for role, metrics in receiver_report.items()],
    )
    write_json(output / "communication_replay.json", replay_rows)
    live_message(f"BS 通訊報告：{output / 'bs_communication_report.json'}", level="OK")
    live_message(f"UE 通訊報告：{output / 'ue_communication_report.json'}", level="OK")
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
            open_plots=not args.no_open_plots,
            minimum_match_ratio=args.minimum_match_ratio,
            maximum_ber=args.maximum_ber,
            maximum_ser=args.maximum_ser,
        )
    except Exception as exc:
        live_message(f"通訊分析失敗：{exc}", level="ERROR")
        return 1
    live_message(f"通訊分析完成：{output}", level="OK")
    print("Communication", flush=True)
    print("├── DL: BS → UE", flush=True)
    print("└── UL: UE → BS", flush=True)
    print("BS 端通訊效能", flush=True)
    bs = report["links"]
    print(
        f"  DL TX: matched={bs['downlink']['matched_frames']} "
        f"coverage={bs['downlink']['matched_frame_coverage']} "
        f"packets={bs['downlink']['matched_packets']} key={bs['downlink']['matching_key']} "
        f"coded_BER={bs['downlink']['coded_ber']} "
        f"coded_coverage={bs['downlink']['coded_ber_coverage']} "
        f"payload_BER={bs['downlink']['information_ber']} "
        f"SER={bs['downlink']['ser']} EVM(dB)={bs['downlink']['evm_db']}",
        flush=True,
    )
    print(
        f"  UL RX: matched={bs['uplink']['matched_frames']} "
        f"coverage={bs['uplink']['matched_frame_coverage']} "
        f"packets={bs['uplink']['matched_packets']} key={bs['uplink']['matching_key']} "
        f"coded_BER={bs['uplink']['coded_ber']} "
        f"coded_coverage={bs['uplink']['coded_ber_coverage']} "
        f"payload_BER={bs['uplink']['information_ber']} "
        f"SER={bs['uplink']['ser']} EVM(dB)={bs['uplink']['evm_db']}",
        flush=True,
    )
    print("UE 端通訊效能", flush=True)
    for direction, endpoint in (("downlink", "DL RX"), ("uplink", "UL TX")):
        metrics = report["links"][direction]
        print(
            f"  {endpoint}: matched={metrics['matched_frames']} "
            f"coverage={metrics['matched_frame_coverage']} packets={metrics['matched_packets']} "
            f"key={metrics['matching_key']} coded_BER={metrics['coded_ber']} "
            f"coded_coverage={metrics['coded_ber_coverage']} "
            f"payload_BER={metrics['information_ber']} "
            f"SER={metrics['ser']} EVM(dB)={metrics['evm_db']}",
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
