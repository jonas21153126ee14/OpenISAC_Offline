import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from prepare_channel_capture import configure_pair, prepare
from experiment_config import hardware_config
from recording_contract import config_issues
from preflight_recording import estimate_capacity
from recording_contract import inspect_inputs
from offline_analysis_common import discover_dataset_roots


class FullCaptureConfig(unittest.TestCase):
    def pair(self):
        return configure_pair(hardware_config("BS", "baseline"), hardware_config("UE", "baseline"), "test")

    def test_disabled_artifact_is_rejected_even_with_isac_full(self):
        for side in range(2):
            for key in ("save_raw_iq", "save_grid", "save_bits", "save_channel", "save_llr"):
                pair = self.pair()
                pair[side]["offline_recorder"][key] = False
                self.assertTrue(config_issues(*pair), (side, key))

    def test_raw_tap_and_full_rd_are_mandatory(self):
        bs, ue = self.pair()
        self.assertEqual(config_issues(bs, ue), [])
        ue["offline_recorder"]["capture_rx_stream_raw_iq"] = False
        self.assertTrue(config_issues(bs, ue))
        bs, ue = self.pair()
        bs["sensing"]["view_range_bins"] = 32
        self.assertTrue(config_issues(bs, ue))

    def test_raw_stream_capacity_is_included(self):
        bs, ue = self.pair()
        with_raw = estimate_capacity(bs, ue)
        ue["offline_recorder"]["capture_rx_stream_raw_iq"] = False
        without_raw = estimate_capacity(bs, ue)
        self.assertGreater(with_raw.ue_rx_stream_bytes, 0)
        self.assertEqual(with_raw.total_bytes - without_raw.total_bytes, with_raw.ue_rx_stream_bytes)

    def test_prepare_keeps_source_snapshot_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "capture"
            bs, ue = prepare(output, "capture")
            for cfg in (bs, ue):
                for name in cfg["offline_recorder"]["yaml_snapshots"]:
                    self.assertTrue((output / name).is_file(), name)
            self.assertFalse(bs["power_control"]["enabled"])
            self.assertFalse(ue["uplink"]["enabled"])
            self.assertTrue((output / "capture_source.zip").is_file())
            with self.assertRaises(FileExistsError):
                prepare(output, "capture")


@unittest.skipUnless(os.environ.get("OPENISAC_RECORDING_FIXTURE"), "requires an actual recorded dataset")
class ActualRecordingContract(unittest.TestCase):
    def test_real_capture_and_missing_channel(self):
        from offline import DatasetLoader
        roots = discover_dataset_roots(Path(os.environ["OPENISAC_RECORDING_FIXTURE"]))
        self.assertTrue(inspect_inputs(roots)["ready"])

        class MissingChannel(DatasetLoader):
            def list_frames(self, *args, **kwargs):
                frames = super().list_frames(*args, **kwargs)
                for frame in frames:
                    if frame.metadata["role"] == "ue_downlink_rx":
                        frame.metadata["artifacts"].pop("channel_est", None)
                        break
                return frames

        with patch("offline.DatasetLoader", MissingChannel):
            result = inspect_inputs(roots)
        self.assertFalse(result["ready"])
        self.assertTrue(any(e["code"] == "missing_analysis_artifacts" for e in result["errors"]))

    def test_raw_capture_without_overlap_is_rejected(self):
        from offline import DatasetLoader
        roots = discover_dataset_roots(Path(os.environ["OPENISAC_RECORDING_FIXTURE"]))

        class WrongWindow(DatasetLoader):
            def list_frames(self, *args, **kwargs):
                frames = super().list_frames(*args, **kwargs)
                for frame in frames:
                    if frame.metadata["role"] == "ue_raw_stream_rx":
                        for chunk in frame.metadata["stream"]["chunks"]:
                            chunk["radio_time_ns"] += 10**15
                return frames

        with patch("offline.DatasetLoader", WrongWindow):
            result = inspect_inputs(roots)
        self.assertFalse(result["ready"])
        self.assertTrue(any(e["code"] == "raw_stream_coverage" for e in result["errors"]))


if __name__ == "__main__":
    unittest.main()
