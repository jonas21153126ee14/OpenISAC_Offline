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

    def test_generated_runtime_config_preserves_frequency_selective_csi(self) -> None:
        source = (ROOT / "scripts" / "configure_power_control_isac_sim.py").read_text(
            encoding="utf-8"
        )
        for contract in (
            '"optimizer_bilevel_max_iterations": 5000',
            '"optimizer_dual_search_rate_samples": 201',
            '"optimizer_dual_search_power_samples": 301',
            '"csi_channel_gain_floor": 1.0e-12',
            '"dynamic_maximum_announcement_retries": 128',
            'parser.add_argument("--bs-max-frames", type=int, default=1000)',
            'parser.add_argument("--ue-max-frames", type=int, default=1000)',
            '"isac": "isac_full"',
            'choices=("communication", "sensing", "isac")',
        ):
            self.assertIn(contract, source)

    def test_full_isac_runner_defaults_to_one_isac_full_capture(self) -> None:
        runner = (
            ROOT / "offline" / "tests" / "run_power_control_isac_point.bash"
        ).read_text(encoding="utf-8")
        validator = (
            ROOT / "offline" / "tests" / "validate_power_control_isac_point.py"
        ).read_text(encoding="utf-8")
        self.assertIn("${POWER_CONTROL_ISAC_MODES:-isac}", runner)
        self.assertIn("--minimum-average-rate", runner)
        self.assertIn('choices=("communication", "sensing", "isac")', validator)

    def test_runner_waits_for_ack_then_activation_before_sustained_payload(self) -> None:
        source = (
            ROOT / "offline" / "tests" / "run_power_control_isac_point.bash"
        ).read_text(encoding="utf-8")
        acknowledged = source.index("power_control_plan_acknowledged")
        activation_probe = source.index("_activation_downlink_udp.log")
        activated = source.index("power_control_plan_activated_ue")
        sustained = source.index('${token}_downlink_udp.log')
        self.assertLess(acknowledged, activation_probe)
        self.assertLess(activation_probe, activated)
        self.assertLess(activated, sustained)

    def test_uplink_encoder_does_not_block_control_ack_behind_udp(self) -> None:
        source = (ROOT / "include" / "UplinkTxEngine.hpp").read_text(
            encoding="utf-8"
        )
        start = source.index("RawUdpPacket* pkt = nullptr;")
        end = source.index("if (!_running.load", start)
        udp_poll = source[start:end]
        self.assertNotIn("while (_running.load", udp_poll)
        self.assertIn("pkt = _raw_udp_buffer.consumer_slot();", udp_poll)

    def test_all_runtime_payload_gates_use_shared_flag_classifier(self) -> None:
        expected_uses = {
            "src/BS.cpp": 1,
            "src/UE.cpp": 1,
            "include/UplinkRxEngine.hpp": 1,
            "include/UplinkTxEngine.hpp": 3,
        }
        for relative, minimum_uses in expected_uses.items():
            with self.subTest(source=relative):
                source = (ROOT / relative).read_text(encoding="utf-8")
                self.assertGreaterEqual(
                    source.count("LdpcPacketFraming::is_user_payload_flags"),
                    minimum_uses,
                )
                self.assertNotIn(
                    "flags == LdpcPacketFraming::kFlags",
                    source,
                )


if __name__ == "__main__":
    unittest.main()
