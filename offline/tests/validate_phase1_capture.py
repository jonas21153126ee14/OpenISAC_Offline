"""Validate a live Power_Control_Phase1 BS/UE simulation capture."""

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


def _session(root: Path, expected_frames: int):
    loader = DatasetLoader(root)
    report = loader.validate()
    if report.errors:
        raise AssertionError(f"{root}: validation errors: {report.errors}")
    frames = loader.list_frames()
    if len(frames) != expected_frames:
        raise AssertionError(
            f"{root}: expected {expected_frames} frames, got {len(frames)}"
        )
    with (root / "dataset.json").open("r", encoding="utf-8") as stream:
        manifest = json.load(stream)
    if manifest.get("status") != schema.DATASET_STATUS_COMPLETE:
        raise AssertionError(f"{root}: dataset did not finish cleanly: {manifest}")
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
    if list(root.rglob("*.partial.*")):
        raise AssertionError(f"{root}: uncommitted frame directory remains")
    return loader, frames


def _assert_phase1_plan(frame) -> None:
    if frame.metadata.get("waveform", {}).get("modulation") != "per_subcarrier":
        raise AssertionError(f"{frame.path}: waveform is not per_subcarrier")
    plan = frame.metadata.get("power_control")
    if not isinstance(plan, dict):
        raise AssertionError(f"{frame.path}: power_control metadata is missing")
    if plan.get("contract") != schema.POWER_CONTROL_CONTRACT_PHASE0:
        raise AssertionError(f"{frame.path}: allocation contract is not Phase 0")
    if plan.get("plan_id") != 1001:
        raise AssertionError(f"{frame.path}: unexpected static plan id")
    names = plan.get("constellation_names")
    fft_size = frame.metadata.get("ofdm", {}).get("fft_size")
    if (
        not isinstance(names, list)
        or len(names) != fft_size
        or any(name != "256QAM" for name in names)
    ):
        raise AssertionError(f"{frame.path}: allocation is not full-band 256QAM")


def _packet_payloads(frame, artifact: str, packets_key: str) -> dict[int, bytes]:
    blob = frame.load_bytes(artifact)
    if blob is None:
        return {}
    result: dict[int, bytes] = {}
    for packet in frame.metadata.get(packets_key, []):
        offset = packet.get("payload_offset")
        size = packet.get("payload_size")
        sequence = packet.get("packet_sequence")
        if not all(isinstance(value, int) for value in (offset, size, sequence)):
            raise AssertionError(f"{frame.path}: invalid {packets_key} mapping")
        result[sequence] = blob[offset : offset + size]
    return result


def _validate_bs(root: Path, expected_frames: int) -> dict[int, bytes]:
    loader, frames = _session(root, expected_frames)
    if loader.list_nodes() != ["bs0"]:
        raise AssertionError(f"{root}: unexpected BS nodes")
    if loader.list_roles("bs0") != [schema.ROLE_BS_DOWNLINK_TX]:
        raise AssertionError(f"{root}: unexpected BS roles")
    packets: dict[int, bytes] = {}
    previous_air_frame_seq: int | None = None
    for frame in frames:
        _assert_phase1_plan(frame)
        required = {"tx_symbol_grid", "tx_resource_type"}
        missing = required.difference(frame.metadata.get("artifacts", {}))
        if missing:
            raise AssertionError(f"{frame.path}: missing BS artifacts {sorted(missing)}")
        if "tx_qpsk_indices" in frame.metadata.get("artifacts", {}):
            raise AssertionError(f"{frame.path}: mixed payload exposed QPSK indices")
        if frame.metadata["provenance"]["tx_grid_source"] != "transmitter_ground_truth":
            raise AssertionError(f"{frame.path}: TX provenance is not ground truth")
        if frame.metadata.get("tx_send_complete") is not True:
            raise AssertionError(f"{frame.path}: TX send did not complete")

        air_frame_seq = frame.identity.get("air_frame_seq")
        if not isinstance(air_frame_seq, int):
            raise AssertionError(f"{frame.path}: air_frame_seq is missing")
        if previous_air_frame_seq is not None and air_frame_seq <= previous_air_frame_seq:
            raise AssertionError(f"{frame.path}: air_frame_seq is not increasing")
        previous_air_frame_seq = air_frame_seq

        grid = frame.load_npy("tx_symbol_grid", required=True)
        resource = frame.load_npy("tx_resource_type", required=True)
        if grid.shape != resource.shape:
            raise AssertionError(f"{frame.path}: TX grid/resource shapes differ")
        tx_packets = frame.metadata.get("tx_packets", [])
        if tx_packets:
            payload_artifacts = {"tx_payload", "tx_bits", "tx_coded_bits"}
            missing = payload_artifacts.difference(
                frame.metadata.get("artifacts", {})
            )
            if missing:
                raise AssertionError(
                    f"{frame.path}: missing payload artifacts {sorted(missing)}"
                )
            coded = np.frombuffer(
                frame.load_bytes("tx_coded_bits", required=True),
                dtype=np.uint8,
            )
            information = np.frombuffer(
                frame.load_bytes("tx_bits", required=True),
                dtype=np.uint8,
            )
            if not np.all((coded == 0) | (coded == 1)):
                raise AssertionError(f"{frame.path}: coded bits are not binary")
            if not np.all((information == 0) | (information == 1)):
                raise AssertionError(f"{frame.path}: information bits are not binary")
            if sum(packet["payload_size"] for packet in tx_packets) != len(
                frame.load_bytes("tx_payload", required=True)
            ):
                raise AssertionError(
                    f"{frame.path}: payload mappings do not cover artifact"
                )
            if sum(
                packet["information_bit_count"] for packet in tx_packets
            ) != information.size:
                raise AssertionError(
                    f"{frame.path}: information mappings do not cover artifact"
                )
            if sum(
                packet["coded_bit_count"] for packet in tx_packets
            ) != coded.size:
                raise AssertionError(
                    f"{frame.path}: coded mappings do not cover artifact"
                )
            if any(packet.get("qpsk_count") != 0 for packet in tx_packets):
                raise AssertionError(
                    f"{frame.path}: mixed payload reported QPSK symbols"
                )
        packets.update(_packet_payloads(frame, "tx_payload", "tx_packets"))
    if not packets:
        raise AssertionError(f"{root}: no transmitted Phase 1 payload was recorded")
    return packets


def _validate_ue(root: Path, expected_frames: int) -> dict[int, bytes]:
    loader, frames = _session(root, expected_frames)
    if loader.list_nodes() != ["ue0"]:
        raise AssertionError(f"{root}: unexpected UE nodes")
    if loader.list_roles("ue0") != [schema.ROLE_UE_DOWNLINK_RX]:
        raise AssertionError(f"{root}: unexpected UE roles")
    packets: dict[int, bytes] = {}
    for frame in frames:
        _assert_phase1_plan(frame)
        artifacts = frame.metadata.get("artifacts", {})
        required = {
            "rx_symbol_grid",
            "rx_equalized_grid",
            "channel_est",
            "channel_anchor_symbols",
        }
        missing = required.difference(artifacts)
        if missing:
            raise AssertionError(f"{frame.path}: missing UE artifacts {sorted(missing)}")
        if frame.metadata["provenance"]["rx_grid_stage"] != "post_fft_pre_equalizer":
            raise AssertionError(f"{frame.path}: pre-EQ provenance is incorrect")
        if frame.metadata["provenance"]["channel_stage"] != "pre_equalizer":
            raise AssertionError(f"{frame.path}: channel provenance is incorrect")
        pre_eq = frame.load_npy("rx_symbol_grid", required=True)
        post_eq = frame.load_npy("rx_equalized_grid", required=True)
        channel = frame.load_npy("channel_est", required=True)
        anchors = frame.load_npy("channel_anchor_symbols", required=True)
        if pre_eq.shape != post_eq.shape:
            raise AssertionError(f"{frame.path}: pre/post-EQ grid shapes differ")
        if channel.ndim != 2 or channel.shape[1] != pre_eq.shape[0]:
            raise AssertionError(f"{frame.path}: channel estimate shape is invalid")
        if anchors.shape != (channel.shape[0],):
            raise AssertionError(f"{frame.path}: channel anchor mapping is invalid")
        rx_packets = frame.metadata.get("rx_packets", [])
        if rx_packets:
            if "decoded_payload" not in artifacts:
                raise AssertionError(f"{frame.path}: decoded payload is missing")
            llr_name = "llr" if "llr" in artifacts else "llr_i16"
            if llr_name not in artifacts:
                raise AssertionError(f"{frame.path}: Phase 1 LLR artifact is missing")
            llrs = frame.load_npy(llr_name, required=True)
            if not np.all(np.isfinite(llrs)):
                raise AssertionError(f"{frame.path}: Phase 1 LLR contains NaN/Inf")
        packets.update(_packet_payloads(frame, "decoded_payload", "rx_packets"))
    if not packets:
        raise AssertionError(f"{root}: UE decoded no Phase 1 payload")
    return packets


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("bs_dataset", type=Path)
    parser.add_argument("ue_dataset", type=Path)
    parser.add_argument("--expected-bs-frames", type=int, default=20)
    parser.add_argument("--expected-ue-frames", type=int, default=10)
    args = parser.parse_args()
    if args.expected_bs_frames < 1 or args.expected_ue_frames < 1:
        parser.error("expected frame counts must be positive")

    tx_packets = _validate_bs(
        args.bs_dataset.resolve(), args.expected_bs_frames
    )
    rx_packets = _validate_ue(
        args.ue_dataset.resolve(), args.expected_ue_frames
    )
    common = sorted(set(tx_packets).intersection(rx_packets))
    if not common:
        raise AssertionError("BS/UE captures contain no common decoded packet sequence")
    for sequence in common:
        if tx_packets[sequence] != rx_packets[sequence]:
            raise AssertionError(f"packet {sequence} differs between BS and UE")
    print(
        json.dumps(
            {
                "bs_packets": len(tx_packets),
                "ue_packets": len(rx_packets),
                "matched_packets": len(common),
                "constellation": "256QAM",
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
