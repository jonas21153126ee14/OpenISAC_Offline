from __future__ import annotations

import unittest

import numpy as np

from offline.RD import (
    OpenISACMTIFilter,
    RadarProcessingConfig,
    apply_openisac_mti,
    estimate_channel,
    range_doppler_from_channel,
)


class RangeDopplerTests(unittest.TestCase):
    def test_channel_estimation_masks_near_zero_tx(self) -> None:
        tx = np.ones((8, 4), dtype=np.complex64)
        tx[3, 2] = 0.0
        expected_native = np.full((8, 4), 2.0 + 0.5j, dtype=np.complex64)
        rx = tx * expected_native

        channel, valid = estimate_channel(rx, tx)

        self.assertEqual(channel.shape, (4, 8))
        self.assertFalse(valid[2, 7])
        self.assertEqual(channel[2, 7], 0.0j)
        np.testing.assert_allclose(channel[valid], 2.0 + 0.5j, rtol=1e-6)

    def test_runtime_fft_peak_and_axes(self) -> None:
        symbol_count = 8
        fft_size = 16
        range_bin = 3
        doppler_bin = 2
        slow = np.arange(symbol_count, dtype=np.float32)[:, None]
        subcarrier = np.arange(fft_size, dtype=np.float32)[None, :]
        channel = np.exp(
            2j
            * np.pi
            * (
                -subcarrier * range_bin / fft_size
                + slow * doppler_bin / symbol_count
            )
        ).astype(np.complex64)
        config = RadarProcessingConfig(
            sample_rate_hz=16.0e6,
            carrier_frequency_hz=2.4e9,
            fft_size=fft_size,
            cp_length=4,
            enable_mti=False,
            range_window=False,
            doppler_window=False,
        )

        result = range_doppler_from_channel(channel, config)

        peak = np.unravel_index(
            np.argmax(np.abs(result.rd_complex)), result.rd_complex.shape
        )
        self.assertEqual(peak, (doppler_bin, range_bin))
        self.assertAlmostEqual(
            result.range_axis_m[1],
            299_792_458.0 / (2.0 * config.sample_rate_hz),
        )

    def test_mti_suppresses_constant_clutter_after_transient(self) -> None:
        channel = np.ones((4096, 4), dtype=np.complex64)
        filtered = apply_openisac_mti(channel)
        initial_rms = float(np.sqrt(np.mean(np.abs(filtered[:32]) ** 2)))
        final_rms = float(np.sqrt(np.mean(np.abs(filtered[-32:]) ** 2)))
        self.assertLess(final_rms, initial_rms * 0.1)

    def test_zero_padded_range_fft_refines_bins_without_changing_extent(self) -> None:
        channel = np.ones((8, 16), dtype=np.complex64)
        result = range_doppler_from_channel(
            channel,
            RadarProcessingConfig(
                sample_rate_hz=16.0e6,
                carrier_frequency_hz=2.4e9,
                fft_size=16,
                cp_length=4,
                range_fft_size=64,
                enable_mti=False,
                range_window=False,
                doppler_window=False,
            ),
        )
        self.assertAlmostEqual(
            result.range_axis_m[1],
            299_792_458.0 / (2.0 * 16.0e6) * (16.0 / 64.0),
        )
        self.assertAlmostEqual(
            result.range_axis_m[-1],
            299_792_458.0 / (2.0 * 16.0e6) * (16.0 / 64.0) * 63,
        )

    def test_stateful_mti_matches_one_contiguous_runtime_stream(self) -> None:
        rng = np.random.default_rng(42)
        channel = (
            rng.normal(size=(64, 6)) + 1j * rng.normal(size=(64, 6))
        ).astype(np.complex64)
        expected = apply_openisac_mti(channel)
        stateful = OpenISACMTIFilter()
        actual = np.concatenate(
            [stateful.apply(channel[:23]), stateful.apply(channel[23:])],
            axis=0,
        )
        np.testing.assert_allclose(actual, expected, rtol=2e-5, atol=2e-5)

    def test_openisac_backend_normalization_removes_coherent_gain(self) -> None:
        channel = np.ones((8, 16), dtype=np.complex64)
        result = range_doppler_from_channel(
            channel,
            RadarProcessingConfig(
                sample_rate_hz=16.0e6,
                carrier_frequency_hz=2.4e9,
                fft_size=16,
                cp_length=4,
                enable_mti=False,
                amplitude_normalization="openisac_backend",
            ),
        )
        self.assertAlmostEqual(float(np.max(np.abs(result.rd_complex))), 1.0, places=5)


if __name__ == "__main__":
    unittest.main()
