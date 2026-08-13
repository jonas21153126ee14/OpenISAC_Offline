from __future__ import annotations

import unittest

import numpy as np

from scripts.analyze_power_control_safety import assess_statistics, waveform_statistics


class PowerControlSafetyTests(unittest.TestCase):
    def test_waveform_statistics(self) -> None:
        values = np.asarray([0.5 + 0.0j, -0.5 + 0.0j], dtype=np.complex64)
        report = waveform_statistics(values)
        self.assertAlmostEqual(float(report["rms"]), 0.5)
        self.assertAlmostEqual(float(report["peak"]), 0.5)
        self.assertAlmostEqual(float(report["papr_db"]), 0.0)

    def test_limits_fail_closed(self) -> None:
        report = waveform_statistics(np.asarray([0.0j, 1.1 + 0.0j]))
        errors = assess_statistics(
            report,
            maximum_rms=0.5,
            maximum_peak=1.0,
            maximum_papr_db=3.0,
        )
        self.assertTrue(any("RMS" in value for value in errors))
        self.assertTrue(any("peak" in value for value in errors))
        self.assertTrue(any("PAPR" in value for value in errors))


if __name__ == "__main__":
    unittest.main()
