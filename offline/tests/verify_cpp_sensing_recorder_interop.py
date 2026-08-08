"""Verify Phase 2 sensing records against the DatasetLoader contract."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

from offline import DatasetLoader


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit(
            "usage: verify_cpp_sensing_recorder_interop.py <fixture-executable>"
        )
    executable = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(
        prefix="openisac-cpp-sensing-recorder-"
    ) as temporary:
        completed = subprocess.run(
            [str(executable), temporary],
            check=True,
            capture_output=True,
            text=True,
        )
        loader = DatasetLoader(Path(completed.stdout.strip()))
        frames = loader.list_frames(role="bs_monostatic_rx_ch2")
        if len(frames) != 2:
            raise AssertionError(f"expected paired frame and sensing batch, got {len(frames)}")
        pair, batch = frames
        if pair.metadata.get("record_kind") != "paired_radio_frame":
            raise AssertionError("paired record identity was not preserved")
        if batch.metadata.get("record_kind") != "sensing_batch":
            raise AssertionError("batch record identity was not preserved")
        if pair.load_iq("rx_raw_iq", required=True).shape != (10,):
            raise AssertionError("aligned sensing RX IQ shape mismatch")
        if pair.load_npy("tx_symbol_grid", required=True).shape != (4, 2):
            raise AssertionError("sensing TX ground-truth grid shape mismatch")
        pre_mti = batch.load_npy("sensing_channel_pre_mti", required=True)
        if pre_mti.shape != (2, 4):
            raise AssertionError(f"pre-MTI channel shape mismatch: {pre_mti.shape}")
        np.testing.assert_equal(pre_mti[1, 3], np.complex64(4.0 + 1.0j))
        post_mti = batch.load_npy("sensing_channel_post_mti", required=True)
        if post_mti.shape != (2, 4):
            raise AssertionError(f"post-MTI channel shape mismatch: {post_mti.shape}")
        np.testing.assert_allclose(
            post_mti[1, 3], np.complex64(2.1887550 + 0.75753534j), rtol=1e-6
        )
        sensing = batch.metadata["sensing"]
        if sensing["selected_symbol_indices"] != [18, 21]:
            raise AssertionError("selected sensing symbols were not preserved")
        if sensing["selected_subcarrier_indices"] != [-2, -1, 0, 1]:
            raise AssertionError("selected sensing subcarriers were not preserved")
        if not sensing["calibration"]["applied"] or not sensing["calibration"]["sha256"]:
            raise AssertionError("calibration provenance is incomplete")
        bistatic = loader.list_frames(role="ue_bistatic")[0]
        if bistatic.metadata["sensing"]["range_reference_bin"] != 1:
            raise AssertionError("bistatic range reference bin was not preserved")
        if bistatic.metadata["sensing"]["range_reference"] != "los_tracking_excess_path":
            raise AssertionError("bistatic range reference convention was not preserved")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
