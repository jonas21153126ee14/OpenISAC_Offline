"""Validate real Phase 2 BS/UE sensing captures.

Usage:
    python3 -B offline/tests/validate_phase2_capture.py DATASET [DATASET ...]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

from offline import DatasetLoader, RadarProcessingConfig, range_doppler_from_channel
from offline import schema


def validate_dataset(root: Path) -> dict[str, object]:
    loader = DatasetLoader(root)
    frames = loader.list_frames()
    paired = [
        frame
        for frame in frames
        if frame.metadata.get("record_kind") == "paired_radio_frame"
    ]
    batches = [
        frame
        for frame in frames
        if frame.metadata.get("record_kind") == "sensing_batch"
    ]
    if not paired:
        raise AssertionError(f"{root}: no paired_radio_frame records")
    if not batches:
        raise AssertionError(f"{root}: no sensing_batch records")

    roles = loader.list_roles()
    if not all(schema.is_standard_role(role) for role in roles):
        raise AssertionError(f"{root}: non-standard sensing role in {roles}")

    for frame in paired:
        role = frame.metadata["role"]
        if schema.is_monostatic_role(role):
            frame.load_iq("rx_raw_iq", required=True)
            frame.load_npy("tx_symbol_grid", required=True)
        elif role == schema.ROLE_UE_BISTATIC:
            frame.load_npy("rx_symbol_grid", required=True)
            frame.load_npy("tx_symbol_grid", required=True)

    for frame in batches:
        sensing = frame.metadata.get("sensing")
        if not isinstance(sensing, dict):
            raise AssertionError(f"{frame.path}: missing sensing metadata")
        pre_mti = frame.load_npy("sensing_channel_pre_mti", required=True)
        expected = (sensing["symbol_count"], sensing["range_fft_size"])
        if tuple(pre_mti.shape) != expected:
            raise AssertionError(
                f"{frame.path}: pre-MTI shape {pre_mti.shape} != {expected}"
            )
        calibration = sensing.get("calibration", {})
        if calibration.get("applied") and not calibration.get("sha256"):
            raise AssertionError(
                f"{frame.path}: applied calibration has no SHA-256 provenance"
            )

    sample = batches[0]
    sensing = sample.metadata["sensing"]
    ofdm = sample.metadata["ofdm"]
    rf = sample.metadata["rf"]
    rd = range_doppler_from_channel(
        sample.load_npy("sensing_channel_pre_mti", mmap_mode=None, required=True),
        RadarProcessingConfig(
            sample_rate_hz=float(ofdm["sample_rate_hz"]),
            carrier_frequency_hz=float(rf["center_frequency_hz"]),
            fft_size=int(ofdm["fft_size"]),
            cp_length=int(ofdm["cp_length"]),
            symbol_stride=int(sensing["symbol_stride"]),
            range_fft_size=int(sensing["range_fft_size"]),
            doppler_fft_size=int(sensing["doppler_fft_size"]),
            monostatic=sensing["mode"] == "monostatic",
            enable_mti=bool(sensing["mti_enabled"]),
        ),
    )
    if not np.isfinite(rd.rd_complex.real).all() or not np.isfinite(
        rd.rd_complex.imag
    ).all():
        raise AssertionError(f"{sample.path}: offline RD contains non-finite values")

    return {
        "dataset": str(root),
        "roles": roles,
        "paired_records": len(paired),
        "sensing_batches": len(batches),
        "rd_shape": list(rd.rd_complex.shape),
        "validation_errors": len(loader.validate().errors),
    }


def main() -> int:
    if len(sys.argv) < 2:
        raise SystemExit(
            "usage: validate_phase2_capture.py DATASET [DATASET ...]"
        )
    summaries = [validate_dataset(Path(value).resolve()) for value in sys.argv[1:]]
    print(json.dumps(summaries, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
