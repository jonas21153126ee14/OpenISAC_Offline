from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from offline import schema
from offline.tests.synthetic_dataset import (
    M_SYMBOLS,
    N_SUBCARRIERS,
    SAMPLE_COUNT,
    SEED,
    build_pair,
    build_synthetic_bs_dataset,
    build_synthetic_ue_dataset,
)


class DatasetContractTest(unittest.TestCase):
    def _build(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        bs_root = build_synthetic_bs_dataset(root=root, seed=SEED)
        ue_root = build_synthetic_ue_dataset(root=root, seed=SEED)
        return root, bs_root, ue_root

    def test_dataset_schema_version_constants(self):
        self.assertEqual(schema.DATASET_SCHEMA, "openisac-offline-dataset")
        self.assertEqual(schema.DATASET_VERSION, "1.0")

    def test_frame_schema_version_constants(self):
        self.assertEqual(schema.FRAME_SCHEMA, "openisac-offline-frame")
        self.assertEqual(schema.FRAME_VERSION, "1.0")

    def test_grid_axis_orders(self):
        self.assertEqual(schema.GRID_AXIS_ORDER, ("subcarrier", "ofdm_symbol"))
        self.assertNotEqual(schema.GRID_AXIS_ORDER, schema.INTERNAL_GRID_AXIS_ORDER)

    def test_standard_roles(self):
        roles = [
            schema.ROLE_BS_DOWNLINK_TX,
            schema.ROLE_UE_DOWNLINK_RX,
            schema.ROLE_UE_BISTATIC,
            schema.ROLE_UE_UPLINK_TX,
            schema.ROLE_BS_UPLINK_RX,
            schema.ROLE_REPLAY,
        ]
        for role in roles:
            self.assertTrue(schema.is_standard_role(role), role)

    def test_role_link_direction_mapping(self):
        expected = {
            schema.ROLE_BS_DOWNLINK_TX: schema.LINK_DIRECTION_DOWNLINK,
            schema.ROLE_UE_DOWNLINK_RX: schema.LINK_DIRECTION_DOWNLINK,
            schema.ROLE_UE_UPLINK_TX: schema.LINK_DIRECTION_UPLINK,
            schema.ROLE_BS_UPLINK_RX: schema.LINK_DIRECTION_UPLINK,
            schema.ROLE_UE_BISTATIC: schema.LINK_DIRECTION_SENSING,
            "bs_monostatic_rx_ch3": schema.LINK_DIRECTION_SENSING,
            schema.ROLE_REPLAY: schema.LINK_DIRECTION_DERIVED,
        }
        for role, direction in expected.items():
            self.assertEqual(schema.expected_link_direction(role), direction)

    def test_monostatic_role_parsing(self):
        self.assertTrue(schema.is_monostatic_role("bs_monostatic_rx_ch0"))
        self.assertEqual(schema.parse_monostatic_channel("bs_monostatic_rx_ch0"), 0)
        self.assertEqual(schema.parse_monostatic_channel("bs_monostatic_rx_ch12"), 12)

    def test_monostatic_role_rejection(self):
        self.assertIsNone(schema.parse_monostatic_channel("bs_monostatic_rx_ch"))
        self.assertIsNone(schema.parse_monostatic_channel("bs_monostatic_rx_ch-1"))
        self.assertIsNone(schema.parse_monostatic_channel("xbs_monostatic_rx_ch1"))
        self.assertIsNone(schema.parse_monostatic_channel("bs_monostatic_rx_ch1_extra"))

    def test_major_version_parser(self):
        self.assertEqual(schema.major_version("1.0"), 1)
        self.assertEqual(schema.major_version("12.34"), 12)
        with self.assertRaises(ValueError):
            schema.major_version("1")
        with self.assertRaises(ValueError):
            schema.major_version("v1.0")

    def test_synthetic_bs_tree(self):
        _, bs_root, _ = self._build()
        expected = [
            "dataset.json",
            "index.jsonl",
            "events.jsonl",
            "recorder_stats.json",
            "configs/BS.yaml",
            "configs/UE.yaml",
            "nodes/bs0/node.json",
            "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/metadata.json",
            "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/config/BS.yaml",
            "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/config/UE.yaml",
            "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/tx_payload.bin",
            "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/tx_bits.bin",
            "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/tx_coded_bits.bin",
            "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/tx_qpsk_indices.npy",
            "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/tx_symbol_grid.npy",
            "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/tx_resource_type.npy",
            "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/tx_raw_iq.bin",
        ]
        for rel in expected:
            self.assertTrue((bs_root / rel).exists(), rel)

    def test_synthetic_ue_tree(self):
        _, _, ue_root = self._build()
        expected = [
            "dataset.json",
            "index.jsonl",
            "events.jsonl",
            "recorder_stats.json",
            "configs/BS.yaml",
            "configs/UE.yaml",
            "nodes/ue0/node.json",
            "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/metadata.json",
            "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/config/BS.yaml",
            "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/config/UE.yaml",
            "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/rx_raw_iq.bin",
            "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/rx_symbol_grid.npy",
            "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/rx_equalized_grid.npy",
            "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/channel_est.npy",
            "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/channel_anchor_symbols.npy",
            "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/llr.npy",
            "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/decoded_payload.bin",
        ]
        for rel in expected:
            self.assertTrue((ue_root / rel).exists(), rel)

    def test_dataset_and_metadata_json_parsable(self):
        _, bs_root, ue_root = self._build()
        for root, node_id, role in [
            (bs_root, "bs0", "bs_downlink_tx"),
            (ue_root, "ue0", "ue_downlink_rx"),
        ]:
            with (root / "dataset.json").open("r", encoding=schema.JSON_ENCODING) as f:
                dataset = json.load(f)
            self.assertEqual(dataset["schema"], schema.DATASET_SCHEMA)
            frame_meta_path = root / "nodes" / node_id / "roles" / role / "frames" / "frame000000000" / "metadata.json"
            with frame_meta_path.open("r", encoding=schema.JSON_ENCODING) as f:
                metadata = json.load(f)
            self.assertEqual(metadata["schema"], schema.FRAME_SCHEMA)

    def test_jsonl_rows_are_valid_objects(self):
        _, bs_root, ue_root = self._build()
        for root in [bs_root, ue_root]:
            for name in ["index.jsonl", "events.jsonl"]:
                with (root / name).open("r", encoding=schema.JSON_ENCODING) as f:
                    rows = [line.strip() for line in f if line.strip()]
                self.assertGreater(len(rows), 0)
                for row in rows:
                    obj = json.loads(row)
                    self.assertIsInstance(obj, dict)

    def test_tx_grid_contract(self):
        _, bs_root, _ = self._build()
        p = bs_root / "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/tx_symbol_grid.npy"
        grid = np.load(p)
        self.assertEqual(grid.dtype.str, schema.COMPLEX64_LE)
        self.assertEqual(grid.shape, (N_SUBCARRIERS, M_SYMBOLS))
        self.assertEqual(grid[3, 2], np.complex64(3 + 2j))

    def test_rx_grids_are_distinct_artifacts(self):
        _, _, ue_root = self._build()
        frame = ue_root / "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000"
        rx_pre = np.load(frame / "rx_symbol_grid.npy")
        rx_eq = np.load(frame / "rx_equalized_grid.npy")
        self.assertFalse(np.array_equal(rx_pre, rx_eq))

    def test_raw_iq_interleaving(self):
        _, bs_root, ue_root = self._build()
        checks = [
            (bs_root / "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/tx_raw_iq.bin"),
            (ue_root / "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/rx_raw_iq.bin"),
        ]
        for p in checks:
            self.assertEqual(p.stat().st_size, 2 * SAMPLE_COUNT * np.dtype(schema.FLOAT32_LE).itemsize)
            raw = np.fromfile(p, dtype=np.dtype(schema.FLOAT32_LE))
            self.assertEqual(raw.size, 2 * SAMPLE_COUNT)
            iq = (raw[0::2] + 1j * raw[1::2]).astype(np.complex64)
            self.assertEqual(iq.size, SAMPLE_COUNT)
            self.assertTrue(np.isfinite(iq).all())

    def test_bits_qpsk_resource_contract(self):
        _, bs_root, _ = self._build()
        frame = bs_root / "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000"
        bits = np.fromfile(frame / "tx_bits.bin", dtype=np.uint8)
        coded = np.fromfile(frame / "tx_coded_bits.bin", dtype=np.uint8)
        qpsk = np.load(frame / "tx_qpsk_indices.npy")
        rmap = np.load(frame / "tx_resource_type.npy")
        self.assertTrue(np.isin(bits, [0, 1]).all())
        self.assertTrue(np.isin(coded, [0, 1]).all())
        self.assertTrue(np.isin(qpsk, [0, 1, 2, 3]).all())
        self.assertEqual(rmap.shape, (N_SUBCARRIERS, M_SYMBOLS))
        self.assertTrue(set(np.unique(rmap)).issubset(schema.RESOURCE_TYPE_VALUES))

    def test_channel_anchor_contract(self):
        _, _, ue_root = self._build()
        frame = ue_root / "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000"
        h = np.load(frame / "channel_est.npy")
        anchor = np.load(frame / "channel_anchor_symbols.npy")
        self.assertEqual(anchor.dtype.str, schema.INT32_LE)
        self.assertEqual(anchor.shape, (h.shape[0],))

    def test_llr_dtype_matches_metadata(self):
        _, _, ue_root = self._build()
        frame = ue_root / "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000"
        with (frame / "metadata.json").open("r", encoding=schema.JSON_ENCODING) as f:
            meta = json.load(f)
        llr = np.load(frame / "llr.npy")
        self.assertEqual(llr.dtype.str, meta["artifacts"]["llr"]["dtype"])
        self.assertIn("llr_convention", meta["artifacts"]["llr"])
        self.assertIn("bit_order", meta["artifacts"]["llr"])
        self.assertIn("scale", meta["artifacts"]["llr"])
        self.assertIn("noise_variance", meta["artifacts"]["llr"])
        self.assertIn("resource_order", meta["artifacts"]["llr"])

    def test_config_snapshots_and_sha256(self):
        _, bs_root, ue_root = self._build()
        for root, node_id, role in [
            (bs_root, "bs0", "bs_downlink_tx"),
            (ue_root, "ue0", "ue_downlink_rx"),
        ]:
            frame = root / "nodes" / node_id / "roles" / role / "frames" / "frame000000000"
            with (frame / "metadata.json").open("r", encoding=schema.JSON_ENCODING) as f:
                meta = json.load(f)
            for cfg in ["BS.yaml", "UE.yaml"]:
                path = frame / "config" / cfg
                self.assertTrue(path.exists())
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                self.assertEqual(digest, meta["configs"][cfg]["sha256"])

    def test_frame_name_and_partial(self):
        _, bs_root, ue_root = self._build()
        for root, node_id, role in [
            (bs_root, "bs0", "bs_downlink_tx"),
            (ue_root, "ue0", "ue_downlink_rx"),
        ]:
            frames_dir = root / "nodes" / node_id / "roles" / role / "frames"
            self.assertTrue((frames_dir / "frame000000000").is_dir())
            self.assertTrue((frames_dir / "frame000000001.partial.writer000001").is_dir())
            self.assertFalse((frames_dir / "frame000000001").exists())

    def test_fixtures_not_in_repo_capture(self):
        root, bs_root, ue_root = self._build()
        repo_root = Path(__file__).resolve().parents[2]
        capture_dir = repo_root / "capture"
        self.assertFalse(capture_dir in bs_root.parents)
        self.assertFalse(capture_dir in ue_root.parents)
        self.assertTrue(root.exists())

    def test_rebuild_same_seed_is_deterministic(self):
        with tempfile.TemporaryDirectory() as t1, tempfile.TemporaryDirectory() as t2:
            p1 = Path(t1)
            p2 = Path(t2)
            build_pair(p1, seed=SEED)
            build_pair(p2, seed=SEED)
            hashes_1 = self._tree_hashes(p1)
            hashes_2 = self._tree_hashes(p2)
            self.assertEqual(hashes_1, hashes_2)

    @staticmethod
    def _tree_hashes(root: Path) -> dict[str, str]:
        out = {}
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            rel = path.relative_to(root).as_posix()
            out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        return out


if __name__ == "__main__":
    unittest.main()
