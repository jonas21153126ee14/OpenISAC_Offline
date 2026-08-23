from __future__ import annotations

import argparse
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np


_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "analyze_sensing_recording.py"
_SPEC = importlib.util.spec_from_file_location("analyze_sensing_recording_video", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
sensing = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = sensing
_SPEC.loader.exec_module(sensing)


class SensingVideoTests(unittest.TestCase):
    def test_tx_only_dataset_reports_that_sensing_cannot_be_reconstructed(self):
        loader = mock.MagicMock()
        loader.manifest = {
            "dataset_id": "usrp_record_run001_bs",
            "profile": "tx_only",
        }
        loader.list_roles.return_value = ["bs_downlink_tx"]
        with (
            mock.patch.object(sensing, "discover_dataset_roots", return_value=[Path("dataset")]),
            mock.patch.object(sensing, "DatasetLoader", return_value=loader),
            self.assertRaisesRegex(RuntimeError, "tx_only.*無法事後重建.*isac_full"),
        ):
            sensing._load(Path("experiment"), "monostatic")

    def test_monostatic_mode_filters_out_bistatic_roles(self):
        loader = mock.MagicMock()
        loader.manifest = {"dataset_id": "mixed", "profile": "isac_full"}
        loader.list_roles.return_value = ["bs_monostatic_rx_ch0", "ue_bistatic"]
        loader.list_nodes.return_value = ["bs0"]
        loader.list_gaps.return_value = []
        loader.validate.return_value = mock.MagicMock(issues=[])
        monostatic = mock.MagicMock()
        monostatic.metadata = {"record_kind": "sensing_batch"}
        loader.list_frames.side_effect = lambda role=None: (
            [monostatic] if role == "bs_monostatic_rx_ch0" else []
        )
        with (
            mock.patch.object(sensing, "discover_dataset_roots", return_value=[Path("dataset")]),
            mock.patch.object(sensing, "DatasetLoader", return_value=loader),
            mock.patch.object(sensing, "artifact_coverage", return_value={}),
        ):
            datasets = sensing._load(Path("experiment"), "monostatic")

        self.assertEqual(datasets[0]["roles"], {"bs_monostatic_rx_ch0": 1})

    def test_bistatic_only_data_is_rejected_in_monostatic_mode(self):
        loader = mock.MagicMock()
        loader.manifest = {"dataset_id": "ue_only", "profile": "sensing_full"}
        loader.list_roles.return_value = ["ue_bistatic"]
        with (
            mock.patch.object(sensing, "discover_dataset_roots", return_value=[Path("dataset")]),
            mock.patch.object(sensing, "DatasetLoader", return_value=loader),
            self.assertRaisesRegex(RuntimeError, "bs_monostatic_rx_ch"),
        ):
            sensing._load(Path("experiment"), "monostatic")

    def test_single_bs_dataset_does_not_require_ue_sensing(self):
        datasets = [
            {
                "dataset_id": "usrp_record_run001_bs",
                "status": "complete",
                "validation_issues": [],
                "recorder_stats": {},
            }
        ]
        frames = [
            {
                "role": "bs_monostatic_rx_ch0",
                "local_capture_index": 0,
                "runtime_rd_available": True,
                "exact_replay_input": True,
                "runtime_offline_correlation": 1.0,
            }
        ]

        anomalies = sensing._sensing_anomalies(datasets, frames, [])

        self.assertFalse(
            any(item["code"] == "missing_side_sensing" for item in anomalies)
        )

    def test_missing_runtime_rd_is_warning_when_offline_replay_is_available(self):
        datasets = [
            {
                "dataset_id": "offline_only",
                "status": "complete",
                "validation_issues": [],
                "recorder_stats": {},
            }
        ]
        frames = [
            {
                "role": "bs_monostatic_rx_ch0",
                "local_capture_index": 0,
                "runtime_rd_available": False,
                "exact_replay_input": True,
                "runtime_offline_correlation": None,
            }
        ]

        anomalies = sensing._sensing_anomalies(datasets, frames, [])

        issue = next(item for item in anomalies if item["code"] == "runtime_rd_missing")
        self.assertEqual(issue["severity"], "warning")

    def test_runtime_comparison_uses_recorded_mti_state(self):
        radar_on = object()
        radar_off = object()
        common = dict(
            sample_rate_hz=50.0e6,
            carrier_frequency_hz=2.4e9,
            fft_size=128,
            cp_length=32,
        )

        selected_on = sensing._select_recorded_rd_replay(
            sensing.RadarProcessingConfig(**common, enable_mti=True),
            radar_on,
            radar_off,
            pre_mti_available=True,
            post_mti_available=True,
        )
        selected_off = sensing._select_recorded_rd_replay(
            sensing.RadarProcessingConfig(**common, enable_mti=False),
            radar_on,
            radar_off,
            pre_mti_available=True,
            post_mti_available=True,
        )

        self.assertIs(selected_on[0], radar_on)
        self.assertEqual(selected_on[3], "mti_on")
        self.assertIs(selected_off[0], radar_off)
        self.assertEqual(selected_off[3], "mti_off")
        self.assertTrue(selected_on[1])
        self.assertTrue(selected_off[1])

    def test_rd_evaluation_ignores_peaks_outside_physical_window(self):
        rd = np.ones((32, 128), dtype=np.complex64)
        rd[2, 50] = 100.0 + 0.0j
        rd[10, 120] = 1000.0 + 0.0j
        ranges = np.arange(128, dtype=np.float64) * 5.0
        velocities = np.fft.fftfreq(32) * 320.0
        args = argparse.Namespace(
            maximum_range_m=500.0,
            maximum_absolute_velocity_mps=40.0,
            cfar_alpha_db=18.5,
            cfar_min_power_db=-80.0,
            cfar_max_targets=8,
            cfar_relative_peak_db=18.0,
        )

        result = sensing._evaluate_rd_view(
            rd, ranges, velocities, args, min_range_bin=1
        )

        self.assertEqual(result["peak_col"], 50)
        self.assertEqual(result["peak_row"], 2)
        self.assertLessEqual(ranges[result["peak_col"]], 500.0)
        self.assertLessEqual(abs(velocities[result["peak_row"]]), 40.0)

    def test_mti_off_can_report_static_dc_target_while_mti_on_excludes_it(self):
        generator = np.random.default_rng(7)
        rd = (
            generator.normal(0.0, 1.0e-3, (32, 128))
            + 1j * generator.normal(0.0, 1.0e-3, (32, 128))
        ).astype(np.complex64)
        rd[0, 40] = 100.0 + 0.0j
        rd[2, 60] = 50.0 + 0.0j
        ranges = np.arange(128, dtype=np.float64) * 5.0
        velocities = np.fft.fftfreq(32) * 320.0
        args = argparse.Namespace(
            maximum_range_m=500.0,
            maximum_absolute_velocity_mps=40.0,
            cfar_alpha_db=18.5,
            cfar_min_power_db=-80.0,
            cfar_max_targets=8,
            cfar_relative_peak_db=18.0,
        )

        mti_on = sensing._evaluate_rd_view(
            rd, ranges, velocities, args, min_range_bin=1, exclude_dc=True
        )
        mti_off = sensing._evaluate_rd_view(
            rd, ranges, velocities, args, min_range_bin=1, exclude_dc=False
        )

        self.assertFalse(any(int(point[0]) == 0 for point in mti_on["points"]))
        self.assertTrue(any(int(point[0]) == 0 for point in mti_off["points"]))

    def test_missing_ffmpeg_returns_warning(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            frame = output / "frame0.png"
            frame.write_bytes(b"png")
            with mock.patch.object(sensing.shutil, "which", return_value=None):
                videos, warnings = sensing._create_video_variants(
                    output,
                    {("dataset", "bs_monostatic_rx_ch0", "mti_on"): [frame]},
                    ffmpeg=None,
                )
        self.assertEqual(videos, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("ffmpeg", warnings[0])

    def test_creates_only_one_times_video_and_preserves_sampled_timeline(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            frames = []
            for index in range(2):
                path = output / f"frame{index}.png"
                path.write_bytes(b"png")
                frames.append(path)

            concat_documents = []

            def fake_run(command, **kwargs):
                del kwargs
                concat_path = Path(command[command.index("-i") + 1])
                concat_documents.append(concat_path.read_text(encoding="utf-8"))
                Path(command[-1]).write_bytes(b"mp4")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch.object(sensing.subprocess, "run", side_effect=fake_run):
                videos, warnings = sensing._create_video_variants(
                    output,
                    {("dataset", "ue_bistatic", "mti_off"): frames},
                    ffmpeg="ffmpeg",
                    source_frame_step=5,
                )

            self.assertEqual(warnings, [])
            self.assertEqual({item["speed"] for item in videos}, {1.0})
            self.assertEqual({item["source_frame_step"] for item in videos}, {5})
            self.assertEqual({item["mti_mode"] for item in videos}, {"mti_off"})
            self.assertTrue(all("mti_off" in Path(item["path"]).name for item in videos))
            self.assertTrue(all("1x" in Path(item["path"]).name for item in videos))
            self.assertTrue(all(Path(item["path"]).is_file() for item in videos))
            self.assertTrue(all("duration 0.500000000" in text for text in concat_documents))
            self.assertFalse(list(output.glob("*.ffconcat")))

    def test_sync_correction_can_be_disabled(self):
        enabled = sensing.parse_args([])
        disabled = sensing.parse_args(["--no-sync-correction"])

        self.assertTrue(enabled.sync_correction)
        self.assertFalse(disabled.sync_correction)
        self.assertEqual(enabled.plot_every_frames, 5)


if __name__ == "__main__":
    unittest.main()
