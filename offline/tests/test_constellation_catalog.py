from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
for _path in (ROOT, ROOT / "scripts"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from offline import schema

_SPEC = importlib.util.spec_from_file_location(
    "analyze_communication_recording",
    ROOT / "scripts" / "analyze_communication_recording.py",
)
assert _SPEC is not None and _SPEC.loader is not None
analysis = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(analysis)


class ConstellationCatalogTest(unittest.TestCase):
    def test_schema_and_offline_catalog_have_the_same_16_names(self) -> None:
        self.assertEqual(set(schema.CONSTELLATION_IDS), set(range(1, 17)))
        self.assertEqual(
            list(schema.CONSTELLATION_NAMES.values()),
            list(analysis.CONSTELLATION_POINTS),
        )

    def test_all_points_are_centered_unit_energy_and_naturally_demappable(self) -> None:
        for constellation_id, name in schema.CONSTELLATION_NAMES.items():
            points = analysis.CONSTELLATION_POINTS[name]
            bits = schema.CONSTELLATION_BITS_PER_SYMBOL[constellation_id]
            self.assertEqual(points.size, 1 << bits, name)
            self.assertAlmostEqual(abs(np.mean(points)), 0.0, places=12, msg=name)
            self.assertAlmostEqual(
                float(np.mean(np.abs(points) ** 2)), 1.0, places=12, msg=name
            )
            labels = analysis._nearest_constellation_labels(points, points)
            np.testing.assert_array_equal(labels, np.arange(points.size), err_msg=name)

    def test_phase_offset_variants_preserve_radii_but_change_points(self) -> None:
        for base, offset in (
            ("B-64APSK", "B-64APSK-offset"),
            ("C-64APSK", "C-64APSK-offset"),
            ("D-16APSK", "D-16APSK-offset"),
        ):
            plain_points = analysis.CONSTELLATION_POINTS[base]
            offset_points = analysis.CONSTELLATION_POINTS[offset]
            np.testing.assert_allclose(
                np.sort(np.abs(plain_points)),
                np.sort(np.abs(offset_points)),
                rtol=0.0,
                atol=1.0e-12,
            )
            self.assertFalse(np.allclose(plain_points, offset_points))


if __name__ == "__main__":
    unittest.main()
