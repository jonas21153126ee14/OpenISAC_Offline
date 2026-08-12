"""Create the BS-only runtime YAML used by the VMware monostatic test."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def _replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise RuntimeError(
            f"expected exactly one {label} field in BS template, found {count}"
        )
    return text.replace(old, new, 1)


def _keep_first_sensing_channel(text: str) -> str:
    block_start = text.index("  rx_channels:\n")
    block_end = text.index("  range_fft_size:", block_start)
    block = text[block_start:block_end]
    channel_markers = [
        index
        for index in range(len(block))
        if block.startswith("    - usrp_channel:", index)
    ]
    if len(channel_markers) < 1:
        raise RuntimeError("BS template has no sensing rx_channels entry")
    if len(channel_markers) == 1:
        return text
    return text[:block_start] + block[: channel_markers[1]] + text[block_end:]


def render_config(
    source: Path,
    output_dir: Path,
    dataset_id: str,
    max_frames: int = 24,
) -> str:
    if max_frames <= 0:
        raise ValueError("max_frames must be greater than zero")
    text = source.read_text(encoding="utf-8")
    replacements = (
        ("session: oisac_sim", "session: oisac_vmware_monostatic", "simulation.session"),
        ("enable_comm_rx: true", "enable_comm_rx: false", "simulation.enable_comm_rx"),
        ("enable_uplink: true", "enable_uplink: false", "simulation.enable_uplink"),
        ("uplink:\n  enabled: true", "uplink:\n  enabled: false", "uplink.enabled"),
        ("rx_channel_count: 4", "rx_channel_count: 1", "sensing.rx_channel_count"),
        (
            "output_dir: ./data/sim_record_run001",
            f"output_dir: {json.dumps(str(output_dir))}",
            "offline_recorder.output_dir",
        ),
        ("dataset_id: sim_record_run001_bs", f"dataset_id: {dataset_id}", "dataset_id"),
        ("profile: isac_full", "profile: sensing_full", "offline_recorder.profile"),
        ("queue_capacity_frames: 256", "queue_capacity_frames: 64", "queue capacity"),
        ("start_trigger: first_payload", "start_trigger: immediate", "start trigger"),
        ("max_frames: 100", f"max_frames: {max_frames}", "maximum frames"),
        ("yaml_snapshots: [BS.yaml, UE.yaml]", "yaml_snapshots: [BS.yaml]", "snapshots"),
    )
    for old, new, label in replacements:
        text = _replace_once(text, old, new, label)
    return _keep_first_sensing_channel(text)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("dataset_id")
    parser.add_argument("--max-frames", type=int, default=24)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    rendered = render_config(
        args.source,
        args.output_dir,
        args.dataset_id,
        max_frames=args.max_frames,
    )
    args.destination.write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
