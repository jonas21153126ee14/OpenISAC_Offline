from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path


_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_communication_noise_sweep.py"
_SPEC = importlib.util.spec_from_file_location("verify_communication_noise_sweep", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
sweep = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = sweep
_SPEC.loader.exec_module(sweep)


def _report(path: Path, coded: float, payload: float, ser: float, matched: int) -> None:
    link = {
        "tx_frames": 100,
        "rx_frames": 100,
        "matched_frames": matched,
        "coded_ber": coded,
        "information_ber": payload,
        "ser": ser,
    }
    path.write_text(
        json.dumps({"health_ok": True, "links": {"downlink": link, "uplink": link}}),
        encoding="utf-8",
    )


class CommunicationNoiseSweepTests(unittest.TestCase):
    def test_degrading_snr_passes_monotonic_trend(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            high = root / "high.json"
            low = root / "low.json"
            _report(high, 0.0, 0.0, 0.0, 100)
            _report(low, 0.08, 0.01, 0.15, 60)

            summary = sweep.build_summary([(3.0, low), (40.0, high)])

            self.assertTrue(summary["trend_ok"])

    def test_nonmonotonic_coded_ber_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            high = root / "high.json"
            middle = root / "middle.json"
            low = root / "low.json"
            _report(high, 0.0, 0.0, 0.0, 100)
            _report(middle, 0.08, 0.0, 0.10, 90)
            _report(low, 0.04, 0.01, 0.15, 80)

            summary = sweep.build_summary(
                [(40.0, high), (10.0, middle), (3.0, low)]
            )

            self.assertFalse(summary["trend_ok"])

    def test_uplink_can_be_selected_as_controlled_direction(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            high = root / "high.json"
            low = root / "low.json"
            _report(high, 0.0, 0.0, 0.0, 100)
            _report(low, 0.05, 0.01, 0.09, 70)

            summary = sweep.build_summary(
                [(40.0, high), (5.0, low)], controlled_direction="uplink"
            )

            self.assertEqual(summary["controlled_link"], "uplink")
            self.assertTrue(summary["trend_ok"])

    def test_noise_power_axis_orders_low_noise_to_high_noise(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            quiet = root / "quiet.json"
            noisy = root / "noisy.json"
            _report(quiet, 0.0, 0.0, 0.0, 100)
            _report(noisy, 0.05, 0.01, 0.09, 70)

            summary = sweep.build_summary(
                [(-45.0, noisy), (-70.0, quiet)],
                controlled_direction="uplink",
                control_axis="noise_power_dbfs",
            )

            self.assertEqual(
                [row["control_value"] for row in summary["points"]],
                [-70.0, -45.0],
            )
            self.assertTrue(summary["trend_ok"])


if __name__ == "__main__":
    unittest.main()
