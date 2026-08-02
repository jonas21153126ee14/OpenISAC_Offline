"""Validate artifacts produced by a live Phase 1 BS/UE simulation capture."""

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


def _assert_session(root: Path, expected_frames: int) -> tuple[DatasetLoader, list]:
    loader = DatasetLoader(root)
    report = loader.validate()
    if report.errors:
        raise AssertionError(f"{root}: validation errors: {report.errors}")
    with (root / "dataset.json").open("r", encoding="utf-8") as stream:
        manifest = json.load(stream)
    if manifest.get("status") != "complete":
        raise AssertionError(f"{root}: dataset status is not complete: {manifest}")
    frames = loader.list_frames()
    if len(frames) != expected_frames:
        raise AssertionError(
            f"{root}: expected {expected_frames} frames, got {len(frames)}"
        )
    partials = list(root.rglob("*.partial.*"))
    if partials:
        raise AssertionError(f"{root}: uncommitted frame directories remain: {partials}")
    with (root / "recorder_stats.json").open("r", encoding="utf-8") as stream:
        stats = json.load(stream)
    for counter in ("frames_selected", "frames_accepted", "frames_committed"):
        if stats.get(counter) != expected_frames:
            raise AssertionError(
                f"{root}: {counter} does not match expected frames: {stats}"
            )
    for counter in (
        "frames_not_submitted",
        "frames_dropped_queue_full",
        "writer_failures",
        "events_dropped_queue_full",
    ):
        if stats.get(counter) != 0:
            raise AssertionError(f"{root}: {counter} is non-zero: {stats}")
    return loader, frames


def _validate_bs(root: Path, expected_frames: int) -> dict[str, int]:
    loader, frames = _assert_session(root, expected_frames)
    if loader.list_nodes() != ["bs0"]:
        raise AssertionError(f"{root}: unexpected nodes {loader.list_nodes()}")
    if loader.list_roles("bs0") != [schema.ROLE_BS_DOWNLINK_TX]:
        raise AssertionError(f"{root}: unexpected BS roles")

    required = {
        "tx_raw_iq",
        "tx_symbol_grid",
        "tx_resource_type",
        "tx_payload",
        "tx_bits",
        "tx_coded_bits",
        "tx_qpsk_indices",
    }
    total_payload_bytes = 0
    previous_air_frame_seq: int | None = None
    for frame in frames:
        missing = required.difference(frame.metadata["artifacts"])
        if missing:
            raise AssertionError(f"{frame.path}: missing BS artifacts {sorted(missing)}")
        if frame.metadata["provenance"]["tx_grid_source"] != "transmitter_ground_truth":
            raise AssertionError(f"{frame.path}: TX provenance is not ground truth")
        if frame.metadata.get("tx_send_complete") is not True:
            raise AssertionError(f"{frame.path}: capture was not committed after a full TX send")

        identity = frame.identity
        air_frame_seq = identity.get("air_frame_seq")
        if not isinstance(air_frame_seq, int):
            raise AssertionError(f"{frame.path}: air_frame_seq is missing")
        if previous_air_frame_seq is not None and air_frame_seq <= previous_air_frame_seq:
            raise AssertionError(f"{frame.path}: air_frame_seq is not strictly increasing")
        previous_air_frame_seq = air_frame_seq

        grid = frame.load_npy("tx_symbol_grid", required=True)
        resource = frame.load_npy("tx_resource_type", required=True)
        qpsk = frame.load_npy("tx_qpsk_indices", required=True)
        coded = np.frombuffer(
            frame.load_bytes("tx_coded_bits", required=True), dtype=np.uint8
        )
        information = np.frombuffer(
            frame.load_bytes("tx_bits", required=True), dtype=np.uint8
        )
        payload = frame.load_bytes("tx_payload", required=True)
        total_payload_bytes += len(payload)

        if grid.shape != resource.shape:
            raise AssertionError(f"{frame.path}: TX grid/resource-map shapes differ")
        if not np.all(qpsk <= 3):
            raise AssertionError(f"{frame.path}: invalid QPSK index")
        if not np.all((coded == 0) | (coded == 1)):
            raise AssertionError(f"{frame.path}: invalid coded bit")
        if not np.all((information == 0) | (information == 1)):
            raise AssertionError(f"{frame.path}: invalid information bit")

        packets = frame.metadata.get("tx_packets", [])
        if not packets:
            raise AssertionError(f"{frame.path}: payload capture has no packet mapping")
        if sum(packet["payload_size"] for packet in packets) != len(payload):
            raise AssertionError(f"{frame.path}: payload packet mappings do not cover artifact")
        if sum(packet["information_bit_count"] for packet in packets) != information.size:
            raise AssertionError(f"{frame.path}: information-bit mappings do not cover artifact")
        if sum(packet["coded_bit_count"] for packet in packets) != coded.size:
            raise AssertionError(f"{frame.path}: coded-bit mappings do not cover artifact")
        if sum(packet["qpsk_count"] for packet in packets) != qpsk.size:
            raise AssertionError(f"{frame.path}: QPSK mappings do not cover artifact")

    return {"frames": len(frames), "payload_bytes": total_payload_bytes}


def _validate_ue(root: Path, expected_frames: int) -> dict[str, int]:
    loader, frames = _assert_session(root, expected_frames)
    if loader.list_nodes() != ["ue0"]:
        raise AssertionError(f"{root}: unexpected nodes {loader.list_nodes()}")
    if loader.list_roles("ue0") != [schema.ROLE_UE_DOWNLINK_RX]:
        raise AssertionError(f"{root}: unexpected UE roles")

    required = {
        "rx_raw_iq",
        "rx_symbol_grid",
        "rx_equalized_grid",
        "channel_est",
        "channel_anchor_symbols",
    }
    total_llrs = 0
    for frame in frames:
        artifacts = frame.metadata["artifacts"]
        missing = required.difference(artifacts)
        if missing:
            raise AssertionError(f"{frame.path}: missing UE artifacts {sorted(missing)}")
        llr_name = "llr" if "llr" in artifacts else "llr_i16" if "llr_i16" in artifacts else None
        if llr_name is None:
            raise AssertionError(f"{frame.path}: missing floating- or fixed-point LLR")
        if frame.metadata["provenance"]["rx_grid_stage"] != "post_fft_pre_equalizer":
            raise AssertionError(f"{frame.path}: pre-EQ grid provenance is incorrect")
        if frame.metadata["provenance"]["channel_stage"] != "pre_equalizer":
            raise AssertionError(f"{frame.path}: channel provenance is incorrect")

        pre_eq = frame.load_npy("rx_symbol_grid", required=True)
        post_eq = frame.load_npy("rx_equalized_grid", required=True)
        channel = frame.load_npy("channel_est", required=True)
        anchors = frame.load_npy("channel_anchor_symbols", required=True)
        llr = frame.load_npy(llr_name, required=True)
        if pre_eq.shape != post_eq.shape:
            raise AssertionError(f"{frame.path}: pre/post-EQ grid shapes differ")
        if channel.ndim != 2 or channel.shape[1] != pre_eq.shape[0]:
            raise AssertionError(f"{frame.path}: channel estimate shape is invalid")
        if anchors.shape != (channel.shape[0],):
            raise AssertionError(f"{frame.path}: channel anchor mapping is invalid")
        total_llrs += int(llr.size)

    return {"frames": len(frames), "llrs": total_llrs}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("bs_dataset", type=Path)
    parser.add_argument("ue_dataset", type=Path)
    parser.add_argument("--expected-frames", type=int, default=3)
    args = parser.parse_args()
    if args.expected_frames < 1:
        parser.error("--expected-frames must be positive")

    result = {
        "bs": _validate_bs(args.bs_dataset.resolve(), args.expected_frames),
        "ue": _validate_ue(args.ue_dataset.resolve(), args.expected_frames),
    }
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
