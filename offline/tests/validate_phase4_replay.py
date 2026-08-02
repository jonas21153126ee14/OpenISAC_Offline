"""Strict IQ/grid/receiver-adapter acceptance test for Phase 4."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

from offline import (  # noqa: E402
    DatasetLoader,
    ReferenceQpskReceiverDSPAdapter,
    ReplayMode,
    ReplaySource,
    schema,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--node-id", required=True)
    parser.add_argument(
        "--role",
        required=True,
        choices=(schema.ROLE_UE_DOWNLINK_RX, schema.ROLE_BS_UPLINK_RX),
    )
    parser.add_argument("--expected-frames", type=int, required=True)
    parser.add_argument("--rtol", type=float, default=3.0e-5)
    parser.add_argument("--atol", type=float, default=3.0e-5)
    parser.add_argument("--dsp-rtol", type=float, default=3.0e-4)
    parser.add_argument("--dsp-atol", type=float, default=1.0e-3)
    args = parser.parse_args()
    if args.expected_frames < 1:
        parser.error("--expected-frames must be positive")

    loader = DatasetLoader(args.dataset.resolve())
    if loader.manifest.get("status") != schema.DATASET_STATUS_COMPLETE:
        raise AssertionError(
            f"strict replay requires a complete dataset, got {loader.manifest.get('status')!r}"
        )
    source_frames = loader.list_frames(node_id=args.node_id, role=args.role)
    if len(source_frames) != args.expected_frames:
        raise AssertionError(
            f"expected {args.expected_frames} source frames, got {len(source_frames)}"
        )
    indices = [int(frame.index_entry["local_capture_index"]) for frame in source_frames]
    if indices != list(range(indices[0], indices[0] + len(indices))):
        raise AssertionError(f"source local capture indices are not contiguous: {indices}")

    iq_source = ReplaySource(loader, args.node_id, args.role, ReplayMode.IQ)
    grid_source = ReplaySource(loader, args.node_id, args.role, ReplayMode.GRID)
    adapter = ReferenceQpskReceiverDSPAdapter()
    max_grid_error = 0.0
    max_equalized_error = 0.0
    max_llr_error = 0.0
    grid_values = 0
    llr_values = 0

    for iq_frame, grid_frame in zip(iq_source, grid_source):
        if iq_frame.local_capture_index != grid_frame.local_capture_index:
            raise AssertionError("IQ and grid replay ordering differs")
        if iq_frame.identity != grid_frame.identity:
            raise AssertionError("IQ and grid replay identities differ")
        grid_delta = np.abs(iq_frame.grid - grid_frame.grid)
        max_grid_error = max(
            max_grid_error,
            float(np.max(grid_delta)) if grid_delta.size else 0.0,
        )
        np.testing.assert_allclose(
            iq_frame.grid, grid_frame.grid, rtol=args.rtol, atol=args.atol
        )
        iq_result = adapter.process(iq_frame)
        grid_result = adapter.process(grid_frame)
        equalized_delta = np.abs(
            iq_result.equalized_grid - grid_result.equalized_grid
        )
        llr_delta = np.abs(iq_result.llr - grid_result.llr)
        max_equalized_error = max(
            max_equalized_error,
            float(np.max(equalized_delta)) if equalized_delta.size else 0.0,
        )
        max_llr_error = max(
            max_llr_error,
            float(np.max(llr_delta)) if llr_delta.size else 0.0,
        )
        np.testing.assert_allclose(
            iq_result.equalized_grid,
            grid_result.equalized_grid,
            rtol=args.dsp_rtol,
            atol=args.dsp_atol,
        )
        np.testing.assert_allclose(
            iq_result.llr,
            grid_result.llr,
            rtol=args.dsp_rtol,
            atol=args.dsp_atol,
        )
        if not np.isfinite(iq_result.llr).all():
            raise AssertionError("receiver adapter produced non-finite LLR")
        grid_values += int(iq_frame.grid.size)
        llr_values += int(iq_result.llr.size)

    report = {
        "dataset_id": loader.manifest.get("dataset_id"),
        "node_id": args.node_id,
        "role": args.role,
        "frames": len(source_frames),
        "grid_values": grid_values,
        "llr_values": llr_values,
        "max_iq_grid_abs_error": max_grid_error,
        "max_adapter_equalized_abs_error": max_equalized_error,
        "max_adapter_llr_abs_error": max_llr_error,
    }
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
