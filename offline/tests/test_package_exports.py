"""Regression tests for public package entry points."""

from __future__ import annotations

import unittest


class PackageExportTests(unittest.TestCase):
    def test_offline_all_preserves_metrics_loader_schema_and_rd(self) -> None:
        import offline

        expected = {
            "DatasetLoader",
            "bit_error_rate",
            "ROLE_UE_UPLINK_TX",
            "RadarProcessingConfig",
            "range_doppler_from_channel",
        }
        self.assertTrue(expected.issubset(set(offline.__all__)))
        for name in expected:
            self.assertTrue(hasattr(offline, name), name)

    def test_sensing_viewer_exposes_lazy_main(self) -> None:
        from scripts.sensing_viewer import main

        self.assertTrue(callable(main))


if __name__ == "__main__":
    unittest.main()
