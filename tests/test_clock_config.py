"""Clock section migration and editor round-trip regression coverage."""
from pathlib import Path
import tempfile
import unittest

import yaml

from scripts import config_web_editor as editor


class ClockConfigTests(unittest.TestCase):
    def round_trip(self, config, role="ue"):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_text(yaml.safe_dump(config), encoding="utf-8")
            data, layout, _, _ = editor.load_yaml_with_layout(role, path, ())
            result = yaml.safe_load(editor.render_yaml(role, layout, data))
        for key in ("clock_source", "time_source"):
            self.assertNotIn(key, result.get("usrp_device", {}))
        return result

    def test_shared_clock_section_round_trips_for_bs_and_ue(self):
        clock = {"clock_source": "gpsdo", "time_source": "external"}
        for role in ("bs", "ue"):
            with self.subTest(role=role):
                result = self.round_trip({"clock_time": clock}, role)
                self.assertEqual(result["clock_time"], clock)

    def test_legacy_ue_clock_settings_are_exported_in_shared_section(self):
        result = self.round_trip({"usrp_device": {
            "device_args": "type=n3xx,addr=192.168.20.2",
            "clock_source": "external", "time_source": "internal",
        }})
        self.assertEqual(result["clock_time"], {
            "clock_source": "external", "time_source": "internal",
        })
        self.assertEqual(result["usrp_device"]["device_args"],
                         "type=n3xx,addr=192.168.20.2")

    def test_shared_values_override_legacy_values_including_empty_time(self):
        clock = {"clock_source": "gpsdo", "time_source": ""}
        result = self.round_trip({
            "clock_time": clock,
            "usrp_device": {"clock_source": "external", "time_source": "external"},
        })
        self.assertEqual(result["clock_time"], clock)

    def test_legacy_fallback_is_per_field(self):
        for key, value, legacy in (
            ("clock_source", "gpsdo", {"time_source": "external"}),
            ("time_source", "internal", {"clock_source": "external"}),
        ):
            with self.subTest(key=key):
                result = self.round_trip({
                    "clock_time": {key: value}, "usrp_device": legacy,
                })
                self.assertEqual(result["clock_time"], {**legacy, key: value})

    def test_missing_clock_values_remain_unspecified(self):
        result = self.round_trip({"usrp_device": {"device_args": "type=n3xx"}})
        self.assertNotIn("clock_time", result)
        result = self.round_trip({"clock_time": {"clock_source": "internal"}})
        self.assertNotIn("time_source", result["clock_time"])

    def test_five_templates_use_the_shared_clock_section(self):
        config_dir = Path(__file__).resolve().parents[1] / "config"
        files = sorted(config_dir.glob("*.yaml"))
        self.assertEqual(len(files), 5)
        for path in files:
            with self.subTest(path=path.name):
                config = yaml.safe_load(path.read_text(encoding="utf-8"))
                self.assertIn("clock_source", config["clock_time"])
                role = "ue" if path.name.startswith("UE") else "bs"
                result = self.round_trip(config, role)
                self.assertEqual(result["clock_time"], config["clock_time"])
                for key in ("clock_source", "time_source"):
                    self.assertNotIn(key, config.get("usrp_device", {}))


if __name__ == "__main__":
    unittest.main()
