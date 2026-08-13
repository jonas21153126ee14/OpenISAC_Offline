from __future__ import annotations

import unittest

from scripts.configure_power_control_isac_sim import CHANNEL_PROFILES, _scaled_taps


class PowerControlIsacSweepTests(unittest.TestCase):
    def test_channel_profiles_are_causal_and_distinct(self) -> None:
        signatures = set()
        for profile in CHANNEL_PROFILES:
            taps = _scaled_taps(profile, 20.0)
            self.assertTrue(taps)
            self.assertTrue(all(int(tap["delay_samples"]) >= 0 for tap in taps))
            signatures.add(tuple((tap["delay_samples"], tap["phase_deg"]) for tap in taps))
        self.assertEqual(len(signatures), len(CHANNEL_PROFILES))

    def test_uplink_gain_tracks_requested_snr(self) -> None:
        low = _scaled_taps("flat_awgn", 5.0)[0]["gain_db"]
        high = _scaled_taps("flat_awgn", 30.0)[0]["gain_db"]
        self.assertAlmostEqual(float(high) - float(low), 25.0)


if __name__ == "__main__":
    unittest.main()
