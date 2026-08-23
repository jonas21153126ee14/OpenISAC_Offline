from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np


_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from sensing_targets import OsCfarParams, run_os_cfar_2d
from analyze_sensing_recording import (
    _bistatic_reference_bin,
    _estimate_los_reference_bin,
    _resolution_metrics,
)
from offline import RadarProcessingConfig


class SensingCfarTests(unittest.TestCase):
    def test_relative_floor_and_nms_reject_sidelobe_cloud(self):
        rd_db = np.full((64, 128), -80.0, dtype=np.float32)
        rd_db[30, 60] = 10.0
        # A deterministic skirt around the physical peak used to produce many
        # independent detections with the old local-only threshold.
        for row in range(25, 36):
            for col in range(53, 68):
                distance = abs(row - 30) + abs(col - 60)
                rd_db[row, col] = max(rd_db[row, col], 2.0 - 1.5 * distance)
        rd_db[45, 95] = -20.0
        points, raw_hits, shown_hits, detector, stats = run_os_cfar_2d(
            rd_db,
            OsCfarParams(
                train_doppler=4,
                train_range=5,
                guard_doppler=1,
                guard_range=1,
                alpha_db=12.0,
                min_power_db=-60.0,
                max_points=8,
                rank_percent=82.0,
                suppress_doppler=5,
                suppress_range=8,
                relative_peak_floor_db=18.0,
            ),
        )
        self.assertEqual(detector, "os-cfar")
        self.assertEqual(shown_hits, 1)
        self.assertEqual(raw_hits, 1)
        np.testing.assert_array_equal(points[0], [30, 60])
        self.assertAlmostEqual(stats["effective_power_min_db"], -8.0)

    def test_min_range_bin_uses_global_matrix_coordinates(self):
        rd_db = np.full((32, 64), -100.0, dtype=np.float32)
        # With train_range=4 and guard_range=1 the active view starts at col 5.
        # A global min_range_bin of 12 must retain col 13; the old double-offset
        # bug incorrectly discarded all active columns through global col 16.
        rd_db[12, 11] = 15.0
        rd_db[12, 13] = 20.0
        points, _, shown_hits, _, _ = run_os_cfar_2d(
            rd_db,
            OsCfarParams(
                train_doppler=3,
                train_range=4,
                guard_doppler=1,
                guard_range=1,
                alpha_db=10.0,
                min_range_bin=12,
                min_power_db=-80.0,
                max_points=4,
                rank_percent=75.0,
                suppress_doppler=1,
                suppress_range=1,
                relative_peak_floor_db=30.0,
            ),
        )
        self.assertEqual(shown_hits, 1)
        np.testing.assert_array_equal(points[0], [12, 13])

    def test_coherent_los_reference_tracks_bistatic_delay_drift(self):
        symbols = 100
        fft_size = 128
        los_bin = 17
        subcarrier = np.arange(fft_size, dtype=np.float32)[None, :]
        slow_time = np.arange(symbols, dtype=np.float32)[:, None]
        los = np.exp(-2j * np.pi * subcarrier * los_bin / fft_size)
        moving_target = 0.2 * np.exp(
            2j
            * np.pi
            * (
                -subcarrier * 26 / fft_size
                + slow_time * 7 / symbols
            )
        )
        observed, confidence = _estimate_los_reference_bin(
            (los + moving_target).astype(np.complex64),
            RadarProcessingConfig(
                sample_rate_hz=50.0e6,
                carrier_frequency_hz=2.4e9,
                fft_size=fft_size,
                cp_length=32,
                range_fft_size=fft_size,
                enable_mti=False,
            ),
            nominal_bin=20,
        )
        self.assertEqual(observed, los_bin)
        self.assertGreater(confidence, 3.0)

    def test_bistatic_reference_scales_with_zero_padded_range_fft(self):
        frame = type(
            "Frame",
            (),
            {
                "metadata": {
                    "ofdm": {"fft_size": 128},
                    "sensing": {
                        "range_fft_size": 256,
                        "range_reference_bin": 17,
                        "range_reference": "los_tracking_excess_path",
                    },
                }
            },
        )()

        reference, source = _bistatic_reference_bin(
            {"root": "."}, frame, "ue_bistatic"
        )

        self.assertEqual(reference, 34)
        self.assertEqual(source, "los_tracking_excess_path")

        subcarrier = np.arange(128, dtype=np.float32)[None, :]
        channel = np.repeat(
            np.exp(-2j * np.pi * subcarrier * 17 / 128), 32, axis=0
        ).astype(np.complex64)
        observed, confidence = _estimate_los_reference_bin(
            channel,
            RadarProcessingConfig(
                sample_rate_hz=50.0e6,
                carrier_frequency_hz=2.4e9,
                fft_size=128,
                cp_length=32,
                range_fft_size=256,
            ),
            nominal_bin=reference,
        )
        self.assertEqual(observed, 34)
        self.assertGreater(confidence, 3.0)

    def test_resolution_is_not_zero_padding_bin_spacing(self):
        metrics = _resolution_metrics(
            RadarProcessingConfig(
                sample_rate_hz=50.0e6,
                carrier_frequency_hz=2.4e9,
                fft_size=128,
                cp_length=32,
                range_fft_size=256,
                doppler_fft_size=64,
            ),
            slow_time_symbols=32,
            range_axis_m=np.arange(256, dtype=np.float64) * 1.5,
            velocity_axis_mps=np.fft.fftfreq(64) * 64.0,
        )

        self.assertEqual(metrics["range_bin_spacing_m"], 1.5)
        self.assertEqual(metrics["range_resolution_m"], 3.0)
        self.assertEqual(metrics["velocity_bin_spacing_mps"], 1.0)
        self.assertEqual(metrics["velocity_resolution_mps"], 2.0)


if __name__ == "__main__":
    unittest.main()
