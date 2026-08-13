"""Verify that the C++ Phase 1 recorder produces a DatasetLoader-compatible tree."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

# CTest invokes this script by absolute path, so add the repository root.
_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

from offline import DatasetLoader


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: verify_cpp_recorder_interop.py <fixture-executable>")

    executable = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="openisac-cpp-recorder-") as temporary:
        completed = subprocess.run(
            [str(executable), temporary],
            check=True,
            capture_output=True,
            text=True,
        )
        dataset_root = Path(completed.stdout.strip())
        loader = DatasetLoader(dataset_root)
        frames = loader.list_frames()
        if len(frames) != 4:
            raise AssertionError(f"expected four C++ recorder frames, got {len(frames)}")

        tx = loader.get_frame("node0", "bs_downlink_tx", 0)
        rx = loader.get_frame("node0", "ue_downlink_rx", 1)
        ul_tx = loader.get_frame("node0", "ue_uplink_tx", 0)
        ul_rx = loader.get_frame("node0", "bs_uplink_rx", 1)

        power_control = tx.metadata.get("power_control", {})
        if power_control.get("contract") != "Power_Control_Phase0":
            raise AssertionError("C++ recorder omitted Power_Control_Phase0 metadata")
        if power_control.get("constellation_names", [None])[0] != "256QAM":
            raise AssertionError("C++ recorder did not preserve the 256QAM allocation")
        candidate = tx.metadata.get("power_control_candidate", {})
        if candidate.get("phase_contract") != "Power_Control_Phase3":
            raise AssertionError("C++ recorder omitted Power_Control_Phase3 candidate")
        if candidate.get("status") != "candidate_not_applied":
            raise AssertionError("Phase3 candidate was not marked diagnostic-only")
        if candidate.get("plan_id") != 3007 or candidate.get("source_air_frame") != 42:
            raise AssertionError("Phase3 candidate identity was not preserved")

        tx_grid = tx.load_npy("tx_symbol_grid")
        if tx_grid is None or tx_grid.shape != (3, 2):
            raise AssertionError("TX grid shape is not canonical")
        np.testing.assert_allclose(
            tx_grid[2, 1], np.complex64(0.70710678 + 0.70710678j)
        )
        tx_iq = tx.load_iq("tx_raw_iq")
        if tx_iq is None or tx_iq.shape != (8,):
            raise AssertionError("TX IQ did not load")
        tx_bits = np.frombuffer(tx.load_bytes("tx_bits", required=True), dtype=np.uint8)
        np.testing.assert_array_equal(tx_bits, np.array([1, 0, 1, 0, 0, 1, 0, 1], dtype=np.uint8))

        rx_grid = rx.load_npy("rx_symbol_grid")
        eq_grid = rx.load_npy("rx_equalized_grid")
        channel = rx.load_npy("channel_est")
        llr = rx.load_npy("llr")
        if rx_grid is None or eq_grid is None or channel is None or llr is None:
            raise AssertionError("RX artifacts did not load")
        if rx_grid.shape != (3, 2) or eq_grid.shape != (3, 2):
            raise AssertionError("RX grid shapes are not canonical")
        if channel.shape != (2, 3):
            raise AssertionError(f"channel anchor shape mismatch: {channel.shape}")
        np.testing.assert_allclose(llr, np.array([-2, -2, 2, 2], dtype=np.float32))

        if ul_tx.metadata["link_direction"] != "uplink":
            raise AssertionError("UL TX link direction is not uplink")
        if ul_rx.metadata["link_direction"] != "uplink":
            raise AssertionError("UL RX link direction is not uplink")
        if ul_tx.load_iq("tx_raw_iq") is None:
            raise AssertionError("UL TX IQ was not written with TX artifact semantics")
        if ul_rx.load_iq("rx_raw_iq") is None:
            raise AssertionError("UL RX IQ was not written with RX artifact semantics")
        duplex_period = ul_tx.metadata.get("duplex_period", {})
        if duplex_period.get("waveform_enabled") is not True:
            raise AssertionError("UL TX duplex-period metadata is incomplete")

        with (dataset_root / "recorder_stats.json").open("r", encoding="utf-8") as stream:
            stats = json.load(stream)
        if stats["frames_committed"] != 4 or stats["writer_failures"] != 0:
            raise AssertionError(f"unexpected recorder statistics: {stats}")

    print("C++ recorder -> NumPy -> DatasetLoader interoperability passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
