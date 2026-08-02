"""Validate Phase 3 UE uplink-TX and BS uplink-RX runtime captures."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

from offline import DatasetLoader, schema


def _assert_dataset(root: Path) -> tuple[DatasetLoader, list]:
    loader = DatasetLoader(root)
    report = loader.validate()
    if report.errors:
        raise AssertionError(f"{root}: validation errors: {report.errors}")
    frames = loader.list_frames()
    if not frames:
        raise AssertionError(f"{root}: dataset has no committed frames")
    partials = list(root.rglob("*.partial.*"))
    if partials:
        raise AssertionError(f"{root}: uncommitted transactions remain: {partials}")
    with (root / "dataset.json").open("r", encoding="utf-8") as stream:
        manifest = json.load(stream)
    if manifest.get("status") != schema.DATASET_STATUS_COMPLETE:
        raise AssertionError(f"{root}: dataset status is not complete: {manifest.get('status')}")
    with (root / "recorder_stats.json").open("r", encoding="utf-8") as stream:
        stats = json.load(stream)
    if stats["frames_committed"] != len(frames):
        raise AssertionError(f"{root}: committed/index counts differ: {stats}")
    for field in (
        "frames_not_submitted",
        "frames_dropped_queue_full",
        "writer_failures",
        "events_dropped_queue_full",
    ):
        if stats[field] != 0:
            raise AssertionError(f"{root}: recorder {field} is non-zero: {stats}")
    return loader, frames


def _reconstruct_tx(grid: np.ndarray, cp_length: int) -> np.ndarray:
    fft_size, symbol_count = grid.shape
    body = np.fft.ifft(grid, axis=0) * (np.sqrt(fft_size) / 4.0)
    symbols = [
        np.concatenate((body[-cp_length:, symbol], body[:, symbol]))
        for symbol in range(symbol_count)
    ]
    return np.concatenate(symbols).astype(np.complex64)


def _fft_rx_window(
    iq: np.ndarray, offset: int, count: int, fft_size: int, cp_length: int
) -> np.ndarray:
    symbol_length = fft_size + cp_length
    if count % symbol_length:
        raise AssertionError("active uplink sample window is not OFDM-symbol aligned")
    symbol_count = count // symbol_length
    active = iq[offset : offset + count].reshape(symbol_count, symbol_length)
    body = active[:, cp_length:]
    return (np.fft.fft(body, axis=1) / np.sqrt(fft_size)).T.astype(np.complex64)


def _assert_duplex_period(frame, iq: np.ndarray, mode: str) -> tuple[int, int]:
    period = frame.metadata.get("duplex_period")
    if not isinstance(period, dict):
        raise AssertionError(f"{frame.path}: missing duplex_period metadata")
    offset = period.get("active_window_offset_samples")
    count = period.get("active_window_sample_count")
    if not isinstance(offset, int) or not isinstance(count, int) or count <= 0:
        raise AssertionError(f"{frame.path}: invalid active uplink window: {period}")
    if offset < 0 or offset + count > iq.size:
        raise AssertionError(f"{frame.path}: active uplink window exceeds IQ period")
    if mode == "tdd":
        if offset <= 0 or count >= iq.size:
            raise AssertionError(f"{frame.path}: TDD window is not a strict sub-window")
    elif offset != 0 or count != iq.size:
        raise AssertionError(f"{frame.path}: FDD window must cover the full period")
    return offset, count


def _validate_ue(root: Path, mode: str) -> dict[str, int]:
    loader, all_frames = _assert_dataset(root)
    frames = [
        f for f in all_frames
        if f.metadata.get("role") == schema.ROLE_UE_UPLINK_TX
    ]
    if not frames:
        raise AssertionError(f"{root}: no {schema.ROLE_UE_UPLINK_TX} frames")
    indices = [int(f.index_entry["local_capture_index"]) for f in frames]
    if indices != list(range(len(frames))):
        raise AssertionError(f"{root}: UL TX role-local indices are not contiguous: {indices}")
    payload_frames = 0
    payload_bytes = 0
    for frame in frames:
        if frame.metadata.get("link_direction") != schema.LINK_DIRECTION_UPLINK:
            raise AssertionError(f"{frame.path}: wrong link direction")
        if frame.metadata["waveform"].get("duplex_mode") != mode:
            raise AssertionError(f"{frame.path}: wrong duplex mode")
        if frame.metadata.get("tx_send_complete") is not True:
            raise AssertionError(f"{frame.path}: incomplete TX send was committed")
        if frame.metadata["provenance"].get("tx_grid_source") != "transmitter_ground_truth":
            raise AssertionError(f"{frame.path}: TX grid is not transmitter ground truth")
        artifacts = frame.metadata["artifacts"]
        required = {"tx_raw_iq", "tx_symbol_grid", "tx_resource_type", "tx_qpsk_indices"}
        missing = required.difference(artifacts)
        if missing:
            raise AssertionError(f"{frame.path}: missing UL TX artifacts {sorted(missing)}")

        iq = frame.load_iq("tx_raw_iq", required=True)
        grid = frame.load_npy("tx_symbol_grid", required=True)
        resource = frame.load_npy("tx_resource_type", required=True)
        qpsk = frame.load_npy("tx_qpsk_indices", required=True)
        offset, count = _assert_duplex_period(frame, iq, mode)
        if grid.shape != resource.shape:
            raise AssertionError(f"{frame.path}: grid/resource-map shapes differ")
        if grid.shape[1] * (grid.shape[0] + frame.metadata["ofdm"]["cp_length"]) != count:
            raise AssertionError(f"{frame.path}: grid and active window dimensions differ")
        np.testing.assert_allclose(
            iq[offset : offset + count],
            _reconstruct_tx(grid, int(frame.metadata["ofdm"]["cp_length"])),
            rtol=2e-5,
            atol=2e-5,
        )
        if mode == "tdd":
            outside = np.concatenate((iq[:offset], iq[offset + count :]))
            if outside.size and np.max(np.abs(outside)) > 1e-7:
                raise AssertionError(f"{frame.path}: TDD IQ outside the UL window is non-zero")
        if not np.all(qpsk <= 3):
            raise AssertionError(f"{frame.path}: invalid QPSK indices")

        packets = frame.metadata.get("tx_packets", [])
        if packets:
            payload_frames += 1
            for name in ("tx_payload", "tx_bits", "tx_coded_bits"):
                if name not in artifacts:
                    raise AssertionError(f"{frame.path}: payload frame lacks {name}")
            payload = frame.load_bytes("tx_payload", required=True)
            information = np.frombuffer(
                frame.load_bytes("tx_bits", required=True), dtype=np.uint8
            )
            coded = np.frombuffer(
                frame.load_bytes("tx_coded_bits", required=True), dtype=np.uint8
            )
            payload_bytes += len(payload)
            if sum(p["payload_size"] for p in packets) != len(payload):
                raise AssertionError(f"{frame.path}: payload packet mapping mismatch")
            if sum(p["information_bit_count"] for p in packets) != information.size:
                raise AssertionError(f"{frame.path}: information-bit mapping mismatch")
            if sum(p["coded_bit_count"] for p in packets) != coded.size:
                raise AssertionError(f"{frame.path}: coded-bit mapping mismatch")
            if sum(p["qpsk_count"] for p in packets) != qpsk.size:
                raise AssertionError(f"{frame.path}: QPSK packet mapping mismatch")
    if payload_frames == 0:
        raise AssertionError(f"{root}: no UL TX capture contains UDP ground truth")
    return {"frames": len(frames), "payload_frames": payload_frames, "payload_bytes": payload_bytes}


def _validate_bs(root: Path, mode: str) -> dict[str, int]:
    loader, all_frames = _assert_dataset(root)
    frames = [
        f for f in all_frames
        if f.metadata.get("role") == schema.ROLE_BS_UPLINK_RX
    ]
    if not frames:
        raise AssertionError(f"{root}: no {schema.ROLE_BS_UPLINK_RX} frames")
    indices = [int(f.index_entry["local_capture_index"]) for f in frames]
    if indices != list(range(len(frames))):
        raise AssertionError(f"{root}: UL RX role-local indices are not contiguous: {indices}")
    llr_values = 0
    for frame in frames:
        if frame.metadata.get("link_direction") != schema.LINK_DIRECTION_UPLINK:
            raise AssertionError(f"{frame.path}: wrong link direction")
        if frame.metadata["waveform"].get("duplex_mode") != mode:
            raise AssertionError(f"{frame.path}: wrong duplex mode")
        artifacts = frame.metadata["artifacts"]
        required = {
            "rx_raw_iq", "rx_symbol_grid", "rx_equalized_grid",
            "channel_est", "channel_anchor_symbols",
        }
        missing = required.difference(artifacts)
        if missing:
            raise AssertionError(f"{frame.path}: missing UL RX artifacts {sorted(missing)}")
        llr_name = "llr" if "llr" in artifacts else "llr_i16" if "llr_i16" in artifacts else None
        if llr_name is None:
            raise AssertionError(f"{frame.path}: no UL RX LLR artifact")

        iq = frame.load_iq("rx_raw_iq", required=True)
        pre_eq = frame.load_npy("rx_symbol_grid", required=True)
        post_eq = frame.load_npy("rx_equalized_grid", required=True)
        channel = frame.load_npy("channel_est", required=True)
        anchors = frame.load_npy("channel_anchor_symbols", required=True)
        llr = frame.load_npy(llr_name, required=True)
        offset, count = _assert_duplex_period(frame, iq, mode)
        if pre_eq.shape != post_eq.shape:
            raise AssertionError(f"{frame.path}: pre/post-EQ shapes differ")
        reconstructed = _fft_rx_window(
            iq, offset, count, pre_eq.shape[0], int(frame.metadata["ofdm"]["cp_length"])
        )
        np.testing.assert_allclose(pre_eq, reconstructed, rtol=3e-5, atol=3e-5)
        if channel.shape != (pre_eq.shape[0],):
            raise AssertionError(f"{frame.path}: UL channel shape is invalid: {channel.shape}")
        if anchors.shape != (1,):
            raise AssertionError(f"{frame.path}: UL channel anchor is invalid")
        if not np.isfinite(llr).all():
            raise AssertionError(f"{frame.path}: LLR contains non-finite values")
        llr_values += int(llr.size)
    return {"frames": len(frames), "llr_values": llr_values}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("bs_dataset", type=Path)
    parser.add_argument("ue_dataset", type=Path)
    parser.add_argument("--duplex-mode", choices=("tdd", "fdd"), required=True)
    args = parser.parse_args()
    result = {
        "duplex_mode": args.duplex_mode,
        "ue_uplink_tx": _validate_ue(args.ue_dataset.resolve(), args.duplex_mode),
        "bs_uplink_rx": _validate_bs(args.bs_dataset.resolve(), args.duplex_mode),
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
