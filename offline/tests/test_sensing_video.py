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

    def test_creates_both_slow_motion_variants(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            frames = []
            for index in range(2):
                path = output / f"frame{index}.png"
                path.write_bytes(b"png")
                frames.append(path)

            def fake_run(command, **kwargs):
                Path(command[-1]).write_bytes(b"mp4")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch.object(sensing.subprocess, "run", side_effect=fake_run):
                videos, warnings = sensing._create_video_variants(
                    output,
                    {("dataset", "ue_bistatic", "mti_off"): frames},
                    ffmpeg="ffmpeg",
                )

            self.assertEqual(warnings, [])
            self.assertEqual({item["speed"] for item in videos}, {0.1, 0.01})
            self.assertEqual({item["mti_mode"] for item in videos}, {"mti_off"})
            self.assertTrue(all("mti_off" in Path(item["path"]).name for item in videos))
            self.assertTrue(all(Path(item["path"]).is_file() for item in videos))
            self.assertFalse(list(output.glob("*.ffconcat")))


if __name__ == "__main__":
    unittest.main()
