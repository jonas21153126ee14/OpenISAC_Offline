from __future__ import annotations

import unittest
from pathlib import Path

from scripts.configure_power_control_isac_sim import CHANNEL_PROFILES, _scaled_taps


ROOT = Path(__file__).resolve().parents[2]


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

    def test_shipped_configs_disable_live_sensing_analysis(self) -> None:
        for path in sorted((ROOT / "config").glob("*.yaml")):
            with self.subTest(config=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertIn("  backend_processing_enabled: false", text)
                output_key = (
                    "mono_sensing_output_enabled"
                    if path.name.startswith("BS_")
                    else "bi_sensing_output_enabled"
                )
                self.assertIn(f"  {output_key}: false", text)

    def test_generated_sensing_config_keeps_dynamic_power_control(self) -> None:
        source = (ROOT / "scripts" / "configure_power_control_isac_sim.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('bs["power_control"] = {', source)
        self.assertIn('ue["power_control"] = {', source)
        self.assertIn('bs["sensing"]["backend_processing_enabled"] = False', source)
        self.assertIn('ue["sensing"]["backend_processing_enabled"] = False', source)
        self.assertIn('bs["network_output"]["mono_sensing_output_enabled"] = False', source)
        self.assertIn('ue["network_output"]["bi_sensing_output_enabled"] = False', source)

        for name, optimizer in (
            ("BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml", "true"),
            ("UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml", "false"),
        ):
            with self.subTest(config=name):
                text = (ROOT / "config" / name).read_text(encoding="utf-8")
                start = text.index("power_control:\n")
                end = text.index("\n# =====", start)
                block = text[start:end]
                self.assertIn("  enabled: true", block)
                self.assertIn(f"  optimizer_enabled: {optimizer}", block)
                self.assertIn("  dynamic_enabled: true", block)


if __name__ == "__main__":
    unittest.main()
