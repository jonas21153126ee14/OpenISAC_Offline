#!/usr/bin/env python3
"""Replay OpenISAC receiver frames through a receiver-DSP adapter."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

from offline import (  # noqa: E402
    ReferenceQpskReceiverDSPAdapter,
    ReplayMode,
    ReplaySource,
    run_replay,
    schema,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Replay Dataset v1 RX IQ or pre-equalizer grids"
    )
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--node-id", required=True)
    parser.add_argument(
        "--role",
        required=True,
        choices=(schema.ROLE_UE_DOWNLINK_RX, schema.ROLE_BS_UPLINK_RX),
    )
    parser.add_argument("--mode", choices=("iq", "grid"), required=True)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--count", type=int)
    parser.add_argument("--adapter", choices=("none", "reference_qpsk"), default="reference_qpsk")
    parser.add_argument("--noise-variance", type=float, default=1.0)
    parser.add_argument("--compare-recorded-grid", action="store_true")
    parser.add_argument("--rtol", type=float, default=3.0e-5)
    parser.add_argument("--atol", type=float, default=3.0e-5)
    args = parser.parse_args()

    source = ReplaySource(
        args.dataset.resolve(),
        args.node_id,
        args.role,
        ReplayMode(args.mode),
        start=args.start,
        count=args.count,
    )
    adapter = (
        None
        if args.adapter == "none"
        else ReferenceQpskReceiverDSPAdapter(noise_variance=args.noise_variance)
    )
    report = run_replay(
        source,
        adapter,
        compare_recorded_grid=args.compare_recorded_grid,
        rtol=args.rtol,
        atol=args.atol,
    )
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    if args.compare_recorded_grid and report["recorded_grid_allclose"] is not True:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
