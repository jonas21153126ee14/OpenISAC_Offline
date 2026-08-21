from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

import numpy as np


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "backend_sensing_viewer.py"
SCRIPTS_DIR = SCRIPT.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from sensing_detection import spectrum_db_levels


class BackendSensingViewerSourceTests(unittest.TestCase):
    def test_all_main_window_signal_handlers_exist(self):
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        main_window = next(
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name == "MainWindow"
        )
        methods = {
            node.name for node in main_window.body if isinstance(node, ast.FunctionDef)
        }
        connected_handlers = {
            node.args[0].attr
            for node in ast.walk(main_window)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "connect"
            and node.args
            and isinstance(node.args[0], ast.Attribute)
            and isinstance(node.args[0].value, ast.Name)
            and node.args[0].value.id == "self"
        }

        self.assertEqual(connected_handlers - methods, set())
        self.assertIn("set_target_sector_range", methods)

    def test_spectrum_levels_cover_low_power_simulation_data(self):
        self.assertEqual(
            spectrum_db_levels(np.asarray([[-42.0, -18.0, 4.0]])),
            (-70.0, 10.0),
        )

    def test_spectrum_levels_have_safe_fallback(self):
        self.assertEqual(
            spectrum_db_levels(np.asarray([[np.nan, np.inf]])),
            (-80.0, 0.0),
        )

    def test_micro_doppler_levels_reserve_high_end_headroom(self):
        values = np.concatenate((np.full(999, -10.0), np.asarray([40.0])))
        self.assertEqual(
            spectrum_db_levels(
                values,
                dynamic_range_db=60.0,
                headroom_db=15.0,
                upper_percentile=99.5,
            ),
            (-50.0, 10.0),
        )


if __name__ == "__main__":
    unittest.main()
