"""Synthetic Dataset v1 fixtures for contract tests only."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Dict, Tuple

import numpy as np

from offline import schema

N_SUBCARRIERS = 8
M_SYMBOLS = 4
SAMPLE_COUNT = 16
SEED = 20260730

_BS_CONFIG_TEXT = "ofdm_frame:\n  fft_size: 8\n  num_symbols: 4\n"
_UE_CONFIG_TEXT = "ofdm_frame:\n  fft_size: 8\n  num_symbols: 4\n"


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _yaml_snapshot_bytes(text: str) -> bytes:
    return text.encode(schema.JSON_ENCODING)


def _write_yaml_snapshot(path: Path, text: str) -> str:
    data = _yaml_snapshot_bytes(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return _sha256_hex(data)


def _write_json(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding=schema.JSON_ENCODING) as f:
        json.dump(obj, f, ensure_ascii=False, allow_nan=False, indent=2)
        f.write("\n")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding=schema.JSON_ENCODING) as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, allow_nan=False))
            f.write("\n")


def _grid_pattern(n: int, m: int) -> np.ndarray:
    k = np.arange(n, dtype=np.float32).reshape(n, 1)
    sym = np.arange(m, dtype=np.float32).reshape(1, m)
    return (k + 1j * sym).astype(np.dtype(schema.COMPLEX64_LE))


def _write_npy(path: Path, array: np.ndarray, dtype: str) -> np.ndarray:
    cast = np.asarray(array).astype(np.dtype(dtype), copy=False)
    np.save(path, cast)
    return cast


def _write_iq_interleaved_f32_le(path: Path, iq: np.ndarray) -> None:
    iq = np.asarray(iq, dtype=np.complex64)
    interleaved = np.empty(iq.size * 2, dtype=np.dtype(schema.FLOAT32_LE))
    interleaved[0::2] = iq.real.astype(np.dtype(schema.FLOAT32_LE), copy=False)
    interleaved[1::2] = iq.imag.astype(np.dtype(schema.FLOAT32_LE), copy=False)
    path.write_bytes(interleaved.tobytes())


def _prepare_common_root(root: Path, dataset_id: str, node_id: str) -> Dict[str, str]:
    dataset_root = root / dataset_id
    dataset_root.mkdir(parents=True, exist_ok=True)
    configs_dir = dataset_root / "configs"
    configs_dir.mkdir(exist_ok=True)
    bs_sha256 = _write_yaml_snapshot(configs_dir / schema.ARTIFACT_CONFIG_BS_YAML, _BS_CONFIG_TEXT)
    ue_sha256 = _write_yaml_snapshot(configs_dir / schema.ARTIFACT_CONFIG_UE_YAML, _UE_CONFIG_TEXT)
    return {
        "dataset_id": dataset_id,
        "node_id": node_id,
        "bs_sha256": bs_sha256,
        "ue_sha256": ue_sha256,
    }


def _dataset_manifest(dataset_id: str, node_id: str) -> dict:
    return {
        "schema": schema.DATASET_SCHEMA,
        "version": schema.DATASET_VERSION,
        "dataset_id": dataset_id,
        "created_utc": "2026-07-30T00:00:00.000000Z",
        "status": schema.DATASET_STATUS_COMPLETE,
        "endianness": schema.BYTE_ORDER,
        "complex_layout": schema.COMPLEX_LAYOUT,
        "grid_axis_order": list(schema.GRID_AXIS_ORDER),
        "git_commit": "unknown",
        "git_dirty": None,
        "build_type": "Release",
        "compiler": "GNU 13.2.0",
        "recorder_version": "1.0.0",
        "nodes": [node_id],
    }


def _node_manifest(node_id: str, role_app: str, sample_rate_hz: float, bs_sha: str, ue_sha: str) -> dict:
    return {
        "node_id": node_id,
        "application": role_app,
        "hostname": "synthetic-host",
        "radio_backend": "sim",
        "device_args_redacted": "sim",
        "clock_source": "internal",
        "time_source": "internal",
        "sample_rate_hz": sample_rate_hz,
        "config_snapshots": {
            schema.ARTIFACT_CONFIG_BS_YAML: {
                "path": "../../configs/BS.yaml",
                "sha256": bs_sha,
            },
            schema.ARTIFACT_CONFIG_UE_YAML: {
                "path": "../../configs/UE.yaml",
                "sha256": ue_sha,
            },
        },
    }


def build_synthetic_bs_dataset(root: Path, seed: int = SEED, include_partial: bool = True) -> Path:
    info = _prepare_common_root(root, dataset_id="synthetic_bs_dataset", node_id="bs0")
    dataset_root = root / info["dataset_id"]
    role = schema.ROLE_BS_DOWNLINK_TX
    frame_name = "frame000000000"
    frame_dir = dataset_root / "nodes" / info["node_id"] / "roles" / role / "frames" / frame_name
    (frame_dir / "config").mkdir(parents=True, exist_ok=True)
    _write_yaml_snapshot(frame_dir / "config" / schema.ARTIFACT_CONFIG_BS_YAML, _BS_CONFIG_TEXT)
    _write_yaml_snapshot(frame_dir / "config" / schema.ARTIFACT_CONFIG_UE_YAML, _UE_CONFIG_TEXT)

    rng = np.random.default_rng(seed)
    grid = _grid_pattern(N_SUBCARRIERS, M_SYMBOLS)
    resource_map = np.array(
        [
            [0, 1, 2, 3],
            [4, 5, 6, 7],
            [8, 9, 255, 1],
            [2, 3, 4, 5],
            [6, 7, 8, 9],
            [0, 1, 255, 2],
            [3, 4, 5, 6],
            [7, 8, 9, 0],
        ],
        dtype=np.uint8,
    )
    iq = (
        np.arange(SAMPLE_COUNT, dtype=np.float32)
        + 1j * np.arange(SAMPLE_COUNT, dtype=np.float32)[::-1]
    ).astype(np.complex64)
    iq += (rng.normal(0, 0.0, SAMPLE_COUNT) + 1j * rng.normal(0, 0.0, SAMPLE_COUNT)).astype(np.complex64)
    payload = bytes([0xAA, 0x55, 0x10, 0xEF])
    bits = np.array([1, 0, 1, 0, 1, 1, 0, 0], dtype=np.uint8)
    coded_bits = np.array([1, 1, 0, 1, 0, 0, 1, 0, 1, 0], dtype=np.uint8)
    qpsk_indices = np.array([0, 1, 2, 3, 0, 2], dtype=np.uint8)

    (frame_dir / schema.ARTIFACT_TX_PAYLOAD_BIN).write_bytes(payload)
    (frame_dir / schema.ARTIFACT_TX_BITS_BIN).write_bytes(bits.tobytes())
    (frame_dir / schema.ARTIFACT_TX_CODED_BITS_BIN).write_bytes(coded_bits.tobytes())
    _write_npy(frame_dir / schema.ARTIFACT_TX_QPSK_INDICES_NPY, qpsk_indices, schema.UINT8)
    _write_npy(frame_dir / schema.ARTIFACT_TX_SYMBOL_GRID_NPY, grid, schema.COMPLEX64_LE)
    _write_npy(frame_dir / schema.ARTIFACT_TX_RESOURCE_TYPE_NPY, resource_map, schema.UINT8)
    _write_iq_interleaved_f32_le(frame_dir / schema.ARTIFACT_TX_RAW_IQ_BIN, iq)

    metadata = {
        "schema": schema.FRAME_SCHEMA,
        "version": schema.FRAME_VERSION,
        "status": schema.FRAME_STATUS_COMPLETE,
        "dataset_id": info["dataset_id"],
        "node_id": info["node_id"],
        "role": role,
        "link_direction": schema.LINK_DIRECTION_DOWNLINK,
        "local_capture_index": 0,
        "identity": {
            "air_frame_seq": 42,
            "frame_start_symbol_index": 0,
            "radio_time_ns": 1000000000,
            "first_sample_index": 0,
            "generation": 1,
            "host_time_ns": 1785328496000000000,
        },
        "ofdm": {
            "fft_size": N_SUBCARRIERS,
            "cp_length": 2,
            "num_symbols": M_SYMBOLS,
            "sync_pos": 1,
            "sample_rate_hz": 1.0e6,
            "bandwidth_hz": 1.0e6,
            "fft_index_order": "native",
        },
        "rf": {
            "center_frequency_hz": 2.4e9,
            "tx_gain_db": 0.0,
            "clock_source": "internal",
            "time_source": "internal",
        },
        "waveform": {
            "modulation": "QPSK",
            "constellation_normalization": "unit_average_power",
            "channel_code": "LDPC",
            "ldpc_k": 504,
            "ldpc_n": 1008,
            "duplex_mode": "tdd",
        },
        "ground_truth_provenance": {
            "tx_grid_source": "transmitter_ground_truth",
            "tx_bits_order": "MSB-first",
        },
        "configs": {
            schema.ARTIFACT_CONFIG_BS_YAML: {
                "path": "config/BS.yaml",
                "sha256": info["bs_sha256"],
            },
            schema.ARTIFACT_CONFIG_UE_YAML: {
                "path": "config/UE.yaml",
                "sha256": info["ue_sha256"],
            },
        },
        "artifacts": {
            "tx_payload": {
                "path": schema.ARTIFACT_TX_PAYLOAD_BIN,
                "dtype": "bytes",
                "shape": [len(payload)],
                "stage": "tx_payload",
            },
            "tx_bits": {"path": schema.ARTIFACT_TX_BITS_BIN, "dtype": schema.UINT8, "shape": [int(bits.size)], "stage": "tx_information_bits"},
            "tx_coded_bits": {"path": schema.ARTIFACT_TX_CODED_BITS_BIN, "dtype": schema.UINT8, "shape": [int(coded_bits.size)], "stage": "tx_coded_bits"},
            "tx_qpsk_indices": {"path": schema.ARTIFACT_TX_QPSK_INDICES_NPY, "dtype": schema.UINT8, "shape": [int(qpsk_indices.size)], "stage": "tx_qpsk_indices"},
            "tx_symbol_grid": {
                "path": schema.ARTIFACT_TX_SYMBOL_GRID_NPY,
                "dtype": schema.COMPLEX64_LE,
                "shape": [N_SUBCARRIERS, M_SYMBOLS],
                "axes": list(schema.GRID_AXIS_ORDER),
                "stage": "post_resource_mapping_pre_ifft",
            },
            "tx_resource_type": {
                "path": schema.ARTIFACT_TX_RESOURCE_TYPE_NPY,
                "dtype": schema.UINT8,
                "shape": [N_SUBCARRIERS, M_SYMBOLS],
                "axes": list(schema.GRID_AXIS_ORDER),
                "stage": "resource_map",
            },
            "tx_raw_iq": {
                "path": schema.ARTIFACT_TX_RAW_IQ_BIN,
                "dtype": "<f4-iq-interleaved",
                "shape": [2 * SAMPLE_COUNT],
                "sample_count": SAMPLE_COUNT,
                "sample_rate_hz": 1.0e6,
                "contains_cp": True,
                "contains_full_frame": True,
                "contains_full_duplex_period": True,
                "digital_scale": 1.0,
                "stage": "post_ifft_cp",
            },
        },
        "build": {
            "git_commit": "unknown",
            "build_type": "Release",
            "build_timestamp_utc": "2026-07-30T00:00:00Z",
            "recorder_version": "1.0.0",
        },
    }
    _write_json(frame_dir / schema.ARTIFACT_METADATA_JSON, metadata)

    _write_json(dataset_root / "dataset.json", _dataset_manifest(info["dataset_id"], info["node_id"]))
    _write_json(
        dataset_root / "nodes" / info["node_id"] / "node.json",
        _node_manifest(info["node_id"], "BS", 1.0e6, info["bs_sha256"], info["ue_sha256"]),
    )
    _write_json(
        dataset_root / "recorder_stats.json",
        {
            "frames_considered": 1,
            "frames_accepted": 1,
            "frames_committed": 1,
            "frames_dropped_queue_full": 0,
            "writer_failures": 0,
        },
    )
    _write_jsonl(
        dataset_root / "index.jsonl",
        [
            {
                "node_id": info["node_id"],
                "role": role,
                "local_capture_index": 0,
                "path": f"nodes/{info['node_id']}/roles/{role}/frames/{frame_name}",
                "radio_time_ns": 1000000000,
                "air_frame_seq": 42,
                "generation": 1,
                "bytes": (frame_dir / schema.ARTIFACT_TX_RAW_IQ_BIN).stat().st_size,
                "artifacts": ["tx_raw_iq", "tx_symbol_grid", "tx_bits"],
                "committed_utc": "2026-07-30T00:00:01.000Z",
            }
        ],
    )
    _write_jsonl(
        dataset_root / "events.jsonl",
        [
            {"event": "recording_started", "node_id": info["node_id"], "role": role, "host_time_ns": 1785328496000000000},
            {"event": "recording_stopped", "node_id": info["node_id"], "role": role, "host_time_ns": 1785328497000000000},
        ],
    )

    if include_partial:
        partial = dataset_root / "nodes" / info["node_id"] / "roles" / role / "frames" / "frame000000001.partial.writer000001"
        partial.mkdir(parents=True, exist_ok=True)
        (partial / "incomplete.txt").write_text("partial", encoding=schema.JSON_ENCODING)

    return dataset_root


def build_synthetic_ue_dataset(root: Path, seed: int = SEED, include_partial: bool = True) -> Path:
    info = _prepare_common_root(root, dataset_id="synthetic_ue_dataset", node_id="ue0")
    dataset_root = root / info["dataset_id"]
    role = schema.ROLE_UE_DOWNLINK_RX
    frame_name = "frame000000000"
    frame_dir = dataset_root / "nodes" / info["node_id"] / "roles" / role / "frames" / frame_name
    (frame_dir / "config").mkdir(parents=True, exist_ok=True)
    _write_yaml_snapshot(frame_dir / "config" / schema.ARTIFACT_CONFIG_BS_YAML, _BS_CONFIG_TEXT)
    _write_yaml_snapshot(frame_dir / "config" / schema.ARTIFACT_CONFIG_UE_YAML, _UE_CONFIG_TEXT)

    rng = np.random.default_rng(seed)
    rx_grid = _grid_pattern(N_SUBCARRIERS, M_SYMBOLS)
    eq_grid = (rx_grid * (1.0 + 0.25j)).astype(np.dtype(schema.COMPLEX64_LE))
    channel_est = np.stack(
        [
            np.arange(N_SUBCARRIERS, dtype=np.float32) + 1j * np.zeros(N_SUBCARRIERS, dtype=np.float32),
            np.arange(N_SUBCARRIERS, dtype=np.float32) + 1j * np.ones(N_SUBCARRIERS, dtype=np.float32),
        ],
        axis=0,
    ).astype(np.dtype(schema.COMPLEX64_LE))
    anchors = np.array([0, 2], dtype=np.dtype(schema.INT32_LE))
    llr = np.linspace(-1.5, 1.5, num=16, dtype=np.float32).astype(np.dtype(schema.FLOAT32_LE))
    iq = (
        np.linspace(0, 1, SAMPLE_COUNT, dtype=np.float32)
        + 1j * np.linspace(1, 0, SAMPLE_COUNT, dtype=np.float32)
    ).astype(np.complex64)
    iq += (rng.normal(0, 0.0, SAMPLE_COUNT) + 1j * rng.normal(0, 0.0, SAMPLE_COUNT)).astype(np.complex64)
    decoded_payload = bytes([0x10, 0x20, 0x30])

    _write_iq_interleaved_f32_le(frame_dir / schema.ARTIFACT_RX_RAW_IQ_BIN, iq)
    _write_npy(frame_dir / schema.ARTIFACT_RX_SYMBOL_GRID_NPY, rx_grid, schema.COMPLEX64_LE)
    _write_npy(frame_dir / schema.ARTIFACT_RX_EQUALIZED_GRID_NPY, eq_grid, schema.COMPLEX64_LE)
    _write_npy(frame_dir / schema.ARTIFACT_CHANNEL_EST_NPY, channel_est, schema.COMPLEX64_LE)
    _write_npy(frame_dir / schema.ARTIFACT_CHANNEL_ANCHOR_SYMBOLS_NPY, anchors, schema.INT32_LE)
    _write_npy(frame_dir / schema.ARTIFACT_LLR_NPY, llr, schema.FLOAT32_LE)
    (frame_dir / schema.ARTIFACT_DECODED_PAYLOAD_BIN).write_bytes(decoded_payload)

    metadata = {
        "schema": schema.FRAME_SCHEMA,
        "version": schema.FRAME_VERSION,
        "status": schema.FRAME_STATUS_COMPLETE,
        "dataset_id": info["dataset_id"],
        "node_id": info["node_id"],
        "role": role,
        "link_direction": schema.LINK_DIRECTION_DOWNLINK,
        "local_capture_index": 0,
        "identity": {
            "air_frame_seq": None,
            "frame_start_symbol_index": None,
            "radio_time_ns": 8123456789000,
            "first_sample_index": 406172839450,
            "generation": 4,
            "host_time_ns": 1785328496123456789,
        },
        "ofdm": {
            "fft_size": N_SUBCARRIERS,
            "cp_length": 2,
            "num_symbols": M_SYMBOLS,
            "sync_pos": 1,
            "sample_rate_hz": 1.0e6,
            "bandwidth_hz": 1.0e6,
            "fft_index_order": "native",
        },
        "rf": {
            "center_frequency_hz": 2.4e9,
            "rx_gain_db": 0.0,
            "clock_source": "internal",
            "time_source": "internal",
        },
        "waveform": {
            "modulation": "QPSK",
            "constellation_normalization": "unit_average_power",
            "channel_code": "LDPC",
            "ldpc_k": 504,
            "ldpc_n": 1008,
            "duplex_mode": "tdd",
        },
        "provenance": {
            "tx_grid_source": None,
            "rx_grid_stage": "post_fft_pre_equalizer",
            "channel_stage": "pre_equalizer",
        },
        "ground_truth_provenance": {
            "tx_grid_source": "transmitter_ground_truth",
            "llr_reference": "synthetic",
        },
        "configs": {
            schema.ARTIFACT_CONFIG_BS_YAML: {
                "path": "config/BS.yaml",
                "sha256": info["bs_sha256"],
            },
            schema.ARTIFACT_CONFIG_UE_YAML: {
                "path": "config/UE.yaml",
                "sha256": info["ue_sha256"],
            },
        },
        "artifacts": {
            "rx_raw_iq": {
                "path": schema.ARTIFACT_RX_RAW_IQ_BIN,
                "dtype": "<f4-iq-interleaved",
                "shape": [2 * SAMPLE_COUNT],
                "sample_count": SAMPLE_COUNT,
                "sample_rate_hz": 1.0e6,
                "contains_cp": True,
                "contains_full_frame": True,
                "contains_full_duplex_period": True,
                "digital_scale": 1.0,
                "stage": "rx_ingest_aligned",
            },
            "rx_symbol_grid": {
                "path": schema.ARTIFACT_RX_SYMBOL_GRID_NPY,
                "dtype": schema.COMPLEX64_LE,
                "shape": [N_SUBCARRIERS, M_SYMBOLS],
                "axes": list(schema.GRID_AXIS_ORDER),
                "stage": "post_fft_pre_equalizer",
            },
            "rx_equalized_grid": {
                "path": schema.ARTIFACT_RX_EQUALIZED_GRID_NPY,
                "dtype": schema.COMPLEX64_LE,
                "shape": [N_SUBCARRIERS, M_SYMBOLS],
                "axes": list(schema.GRID_AXIS_ORDER),
                "stage": "post_equalizer",
            },
            "channel_est": {
                "path": schema.ARTIFACT_CHANNEL_EST_NPY,
                "dtype": schema.COMPLEX64_LE,
                "shape": [int(channel_est.shape[0]), int(channel_est.shape[1])],
                "axes": ["anchor", "subcarrier"],
                "stage": "pre_equalizer",
            },
            "channel_anchor_symbols": {
                "path": schema.ARTIFACT_CHANNEL_ANCHOR_SYMBOLS_NPY,
                "dtype": schema.INT32_LE,
                "shape": [int(anchors.size)],
                "axes": ["anchor"],
                "stage": "pre_equalizer",
            },
            "llr": {
                "path": schema.ARTIFACT_LLR_NPY,
                "dtype": schema.FLOAT32_LE,
                "shape": [int(llr.size)],
                "llr_convention": "positive_means_bit_0",
                "bit_order": "MSB-first",
                "scale": 1.0,
                "noise_variance": 0.01,
                "resource_order": "payload_re_order",
                "stage": "demapper_output",
            },
            "decoded_payload": {
                "path": schema.ARTIFACT_DECODED_PAYLOAD_BIN,
                "dtype": "bytes",
                "shape": [len(decoded_payload)],
                "stage": "decoder_output",
            },
        },
        "build": {
            "git_commit": "unknown",
            "build_type": "Release",
            "build_timestamp_utc": "2026-07-30T00:00:00Z",
            "recorder_version": "1.0.0",
        },
    }
    _write_json(frame_dir / schema.ARTIFACT_METADATA_JSON, metadata)

    _write_json(dataset_root / "dataset.json", _dataset_manifest(info["dataset_id"], info["node_id"]))
    _write_json(
        dataset_root / "nodes" / info["node_id"] / "node.json",
        _node_manifest(info["node_id"], "UE", 1.0e6, info["bs_sha256"], info["ue_sha256"]),
    )
    _write_json(
        dataset_root / "recorder_stats.json",
        {
            "frames_considered": 1,
            "frames_accepted": 1,
            "frames_committed": 1,
            "frames_dropped_queue_full": 0,
            "writer_failures": 0,
        },
    )
    _write_jsonl(
        dataset_root / "index.jsonl",
        [
            {
                "node_id": info["node_id"],
                "role": role,
                "local_capture_index": 0,
                "path": f"nodes/{info['node_id']}/roles/{role}/frames/{frame_name}",
                "radio_time_ns": 8123456789000,
                "air_frame_seq": None,
                "generation": 4,
                "bytes": (frame_dir / schema.ARTIFACT_RX_RAW_IQ_BIN).stat().st_size,
                "artifacts": ["rx_raw_iq", "rx_symbol_grid", "channel_est", "llr"],
                "committed_utc": "2026-07-30T00:00:01.000Z",
            }
        ],
    )
    _write_jsonl(
        dataset_root / "events.jsonl",
        [
            {"event": "recording_started", "node_id": info["node_id"], "role": role, "host_time_ns": 1785328496000000000},
            {"event": "recording_stopped", "node_id": info["node_id"], "role": role, "host_time_ns": 1785328497000000000},
        ],
    )

    if include_partial:
        partial = dataset_root / "nodes" / info["node_id"] / "roles" / role / "frames" / "frame000000001.partial.writer000001"
        partial.mkdir(parents=True, exist_ok=True)
        (partial / "incomplete.txt").write_text("partial", encoding=schema.JSON_ENCODING)

    return dataset_root


def build_pair(root: Path, seed: int = SEED) -> Tuple[Path, Path]:
    """Build both BS and UE synthetic datasets under the same temporary root."""
    bs = build_synthetic_bs_dataset(root=root, seed=seed)
    ue = build_synthetic_ue_dataset(root=root, seed=seed)
    return bs, ue
