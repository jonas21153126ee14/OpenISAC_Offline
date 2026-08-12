from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "offline" / "tests" / "prepare_vmware_monostatic_config.py"
SPEC = importlib.util.spec_from_file_location("prepare_vmware_monostatic_config", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
config = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = config
SPEC.loader.exec_module(config)


class VmwareMonostaticConfigTests(unittest.TestCase):
    def test_rendered_config_is_bs_only_sensing_capture(self):
        output_dir = Path("/tmp/openisac vmware monostatic")
        rendered = config.render_config(
            ROOT / "config" / "BS_Sim_Record.yaml",
            output_dir,
            "vmware_bs_monostatic_sim",
        )

        self.assertIn("session: oisac_vmware_monostatic", rendered)
        self.assertIn("enable_comm_rx: false", rendered)
        self.assertIn("enable_sensing_rx: true", rendered)
        self.assertIn("enable_uplink: false", rendered)
        self.assertIn("uplink:\n  enabled: false", rendered)
        self.assertIn("rx_channel_count: 1", rendered)
        self.assertEqual(rendered.count("    - usrp_channel:"), 1)
        self.assertIn(f"output_dir: {json.dumps(str(output_dir))}", rendered)
        self.assertIn("dataset_id: vmware_bs_monostatic_sim", rendered)
        self.assertIn("profile: sensing_full", rendered)
        self.assertIn("start_trigger: immediate", rendered)
        self.assertIn("max_frames: 24", rendered)
        self.assertIn("yaml_snapshots: [BS.yaml]", rendered)

    def test_rendered_config_accepts_one_hundred_frames(self):
        rendered = config.render_config(
            ROOT / "config" / "BS_Sim_Record.yaml",
            Path("/tmp/openisac-vmware-100f"),
            "vmware_bs_monostatic_sim",
            max_frames=100,
        )
        self.assertIn("max_frames: 100", rendered)

    def test_rendered_config_rejects_unbounded_or_negative_frames(self):
        for max_frames in (0, -1):
            with self.subTest(max_frames=max_frames):
                with self.assertRaisesRegex(ValueError, "greater than zero"):
                    config.render_config(
                        ROOT / "config" / "BS_Sim_Record.yaml",
                        Path("/tmp/openisac-vmware-invalid"),
                        "vmware_bs_monostatic_sim",
                        max_frames=max_frames,
                    )


if __name__ == "__main__":
    unittest.main()
