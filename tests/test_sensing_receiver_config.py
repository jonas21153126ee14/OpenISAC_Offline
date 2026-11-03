"""Actual receiver selection must survive the BS/UE config-editor workflow."""
from pathlib import Path
import tempfile
import unittest

import yaml

from scripts import config_web_editor as editor


ROOT = Path(__file__).resolve().parents[1]


class SensingReceiverConfigTests(unittest.TestCase):
    def test_bs_and_ue_editor_round_trip_both_receivers(self):
        for role in ("bs", "ue"):
            for mode in ("MF", "RF"):
                with self.subTest(role=role, receiver=mode), tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "config.yaml"
                    config = {"sensing": {"receiver": mode},
                              "power_control": {"enabled": True, "optimizer_sensing_mode": "auto",
                                                "allocations": [{"start": 0, "end": 7, "constellation": "16QAM", "power_linear": 0.5}]}}
                    path.write_text(yaml.safe_dump(config), encoding="utf-8")
                    data, layout, _, _ = editor.load_yaml_with_layout(role, path, ())
                    restored = yaml.safe_load(editor.render_yaml(role, layout, data))
                    self.assertEqual(restored["sensing"]["receiver"], mode)
                    self.assertEqual(restored["power_control"], config["power_control"])

    def test_live_templates_expose_receiver_and_matching_optimizer(self):
        paths = sorted((ROOT / "config").glob("*.yaml"))
        self.assertEqual(len(paths), 5)
        for path in paths:
            with self.subTest(path=path.name):
                config = yaml.safe_load(path.read_text(encoding="utf-8"))
                # Live YAML is user-selectable; do not force it back to RF.
                self.assertIn(config["sensing"]["receiver"], ("RF", "MF"))
                if config.get("power_control", {}).get("optimizer_enabled"):
                    self.assertEqual(config["power_control"]["optimizer_sensing_mode"], "auto")


if __name__ == "__main__":
    unittest.main()
