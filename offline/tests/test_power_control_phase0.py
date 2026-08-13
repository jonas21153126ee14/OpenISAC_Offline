from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from offline import schema
from offline.DatasetLoader import DatasetFormatError, DatasetLoader
from offline.tests.synthetic_dataset import N_SUBCARRIERS, SEED, build_synthetic_bs_dataset


class PowerControlPhase0DatasetTest(unittest.TestCase):
    def _build(self) -> tuple[Path, Path]:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = build_synthetic_bs_dataset(Path(temporary.name), seed=SEED)
        metadata_path = (
            root
            / "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/metadata.json"
        )
        return root, metadata_path

    @staticmethod
    def _valid_plan() -> dict:
        ids = [schema.CONSTELLATION_ID_256QAM] * N_SUBCARRIERS
        return {
            "contract": schema.POWER_CONTROL_CONTRACT_PHASE0,
            "wire_version": schema.POWER_CONTROL_WIRE_VERSION,
            "plan_id": 9,
            "activation_frame": 0,
            "sensing_mode": schema.POWER_CONTROL_SENSING_MODE_MF,
            "coherent_symbols": 16,
            "allocation_axis": schema.POWER_CONTROL_ALLOCATION_AXIS,
            "constraints": {
                "average_power": 6.0,
                "peak_power": 10.0,
                "minimum_average_rate": 6.0,
                "ber_threshold": 1.0e-4,
            },
            "constellation_ids": ids,
            "constellation_names": [schema.CONSTELLATION_NAMES[item] for item in ids],
            "bits_per_symbol": [
                schema.CONSTELLATION_BITS_PER_SYMBOL[item] for item in ids
            ],
            "power_linear": [6.0] * N_SUBCARRIERS,
        }

    @staticmethod
    def _write_plan(metadata_path: Path, plan: dict) -> None:
        metadata = json.loads(metadata_path.read_text(encoding=schema.JSON_ENCODING))
        metadata["power_control"] = plan
        metadata_path.write_text(
            json.dumps(metadata, indent=2) + "\n",
            encoding=schema.JSON_ENCODING,
        )

    def test_phase0_schema_exposes_256qam(self):
        self.assertEqual(
            schema.CONSTELLATION_NAMES[schema.CONSTELLATION_ID_256QAM],
            "256QAM",
        )
        self.assertEqual(
            schema.CONSTELLATION_BITS_PER_SYMBOL[schema.CONSTELLATION_ID_256QAM],
            8,
        )

    def test_valid_plan_loads_and_is_preserved(self):
        root, metadata_path = self._build()
        self._write_plan(metadata_path, self._valid_plan())
        frame = DatasetLoader(root).get_frame("bs0", schema.ROLE_BS_DOWNLINK_TX, 0)
        self.assertEqual(frame.metadata["power_control"]["plan_id"], 9)
        self.assertEqual(
            frame.metadata["power_control"]["constellation_names"][0],
            "256QAM",
        )

    def test_unknown_constellation_is_rejected(self):
        root, metadata_path = self._build()
        plan = self._valid_plan()
        plan["constellation_ids"][0] = 999
        self._write_plan(metadata_path, plan)
        with self.assertRaises(DatasetFormatError):
            DatasetLoader(root)

    def test_fft_length_mismatch_is_rejected(self):
        root, metadata_path = self._build()
        plan = self._valid_plan()
        plan["power_linear"].pop()
        self._write_plan(metadata_path, plan)
        with self.assertRaises(DatasetFormatError):
            DatasetLoader(root)

    def test_average_power_mismatch_is_rejected(self):
        root, metadata_path = self._build()
        plan = self._valid_plan()
        plan["constraints"]["average_power"] = 5.0
        self._write_plan(metadata_path, plan)
        with self.assertRaises(DatasetFormatError):
            DatasetLoader(root)

    def test_constellation_name_mismatch_is_rejected(self):
        root, metadata_path = self._build()
        plan = self._valid_plan()
        plan["constellation_names"][0] = "QPSK"
        self._write_plan(metadata_path, plan)
        with self.assertRaises(DatasetFormatError):
            DatasetLoader(root)


if __name__ == "__main__":
    unittest.main()
