from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
import warnings
from pathlib import Path

import numpy as np

from offline import schema
from offline.DatasetLoader import (
    ArtifactValidationError,
    DatasetFormatError,
    DatasetLoader,
    DuplicateFrameError,
    MissingArtifactError,
    OfflineFrame,
    SchemaVersionError,
)
from offline.tests.synthetic_dataset import (
    M_SYMBOLS,
    N_SUBCARRIERS,
    SAMPLE_COUNT,
    SEED,
    build_synthetic_bs_dataset,
    build_synthetic_ue_dataset,
)


class DatasetLoaderTest(unittest.TestCase):
    def _build_bs(self) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        return build_synthetic_bs_dataset(root=root, seed=SEED)

    def _build_ue(self) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        return build_synthetic_ue_dataset(root=root, seed=SEED)

    def test_config_snapshot_sha256_immutable_bytes(self):
        for dataset_root, node_id, role in [
            (self._build_bs(), "bs0", schema.ROLE_BS_DOWNLINK_TX),
            (self._build_ue(), "ue0", schema.ROLE_UE_DOWNLINK_RX),
        ]:
            frame = dataset_root / "nodes" / node_id / "roles" / role / "frames" / "frame000000000"
            with (frame / "metadata.json").open("r", encoding=schema.JSON_ENCODING) as f:
                metadata = json.load(f)
            for cfg in [schema.ARTIFACT_CONFIG_BS_YAML, schema.ARTIFACT_CONFIG_UE_YAML]:
                cfg_path = (frame / metadata["configs"][cfg]["path"]).resolve()
                raw = cfg_path.read_bytes()
                self.assertNotIn(b"\r\n", raw)
                digest = hashlib.sha256(raw).hexdigest()
                self.assertEqual(digest, metadata["configs"][cfg]["sha256"])

    def test_legacy_frame_local_config_snapshot_is_still_supported(self):
        dataset_root = self._build_bs()
        frame = dataset_root / "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000"
        metadata_path = frame / "metadata.json"
        metadata = json.loads(metadata_path.read_text(encoding=schema.JSON_ENCODING))
        legacy = frame / "config"
        legacy.mkdir()
        for cfg in [schema.ARTIFACT_CONFIG_BS_YAML, schema.ARTIFACT_CONFIG_UE_YAML]:
            shutil.copyfile(dataset_root / "configs" / cfg, legacy / cfg)
            metadata["configs"][cfg]["path"] = f"config/{cfg}"
        metadata_path.write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
            encoding=schema.JSON_ENCODING,
        )

        loader = DatasetLoader(dataset_root)

        self.assertEqual(len(loader.list_frames()), 1)

    def test_load_synthetic_bs_dataset(self):
        loader = DatasetLoader(self._build_bs())
        frame = loader.get_frame("bs0", schema.ROLE_BS_DOWNLINK_TX, 0)
        self.assertEqual(frame.metadata["role"], schema.ROLE_BS_DOWNLINK_TX)

    def test_load_synthetic_ue_dataset(self):
        loader = DatasetLoader(self._build_ue())
        frame = loader.get_frame("ue0", schema.ROLE_UE_DOWNLINK_RX, 0)
        self.assertEqual(frame.metadata["role"], schema.ROLE_UE_DOWNLINK_RX)

    def test_list_nodes_roles_frames(self):
        loader = DatasetLoader(self._build_bs())
        self.assertEqual(loader.list_nodes(), ["bs0"])
        self.assertEqual(loader.list_roles("bs0"), [schema.ROLE_BS_DOWNLINK_TX])
        frames = loader.list_frames(node_id="bs0", role=schema.ROLE_BS_DOWNLINK_TX)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].index_entry["local_capture_index"], 0)

    def test_partial_directory_is_ignored(self):
        root = self._build_bs()
        partial = root / "nodes/bs0/roles/bs_downlink_tx/frames/frame000000001.partial.writer000001"
        self.assertTrue(partial.is_dir())
        loader = DatasetLoader(root)
        self.assertEqual(len(loader.list_frames("bs0", schema.ROLE_BS_DOWNLINK_TX)), 1)
        with self.assertRaisesRegex(DatasetFormatError, "Frame not found"):
            loader.get_frame("bs0", schema.ROLE_BS_DOWNLINK_TX, 1)

    def test_get_frame_returns_structured_offlineframe(self):
        loader = DatasetLoader(self._build_bs())
        frame = loader.get_frame("bs0", schema.ROLE_BS_DOWNLINK_TX, 0)
        self.assertIsInstance(frame, OfflineFrame)
        self.assertTrue(frame.path.is_dir())
        self.assertIsInstance(frame.index_entry, dict)
        self.assertIsInstance(frame.metadata, dict)
        self.assertIsInstance(frame.identity, dict)

    def test_npy_dtype_shape_and_mmap_loading(self):
        loader = DatasetLoader(self._build_bs())
        frame = loader.get_frame("bs0", schema.ROLE_BS_DOWNLINK_TX, 0)
        arr = frame.load_npy("tx_symbol_grid")
        self.assertEqual(arr.dtype.str, schema.COMPLEX64_LE)
        self.assertEqual(arr.shape, (N_SUBCARRIERS, M_SYMBOLS))
        self.assertIsInstance(arr, np.memmap)

    def test_raw_iq_interleaved_roundtrip(self):
        loader = DatasetLoader(self._build_ue())
        frame = loader.get_frame("ue0", schema.ROLE_UE_DOWNLINK_RX, 0)
        iq = frame.load_iq("rx_raw_iq", required=True)
        self.assertIsInstance(iq, np.memmap)
        self.assertEqual(iq.dtype, np.complex64)
        self.assertEqual(iq.shape, (SAMPLE_COUNT,))
        self.assertFalse(iq.flags.writeable)
        self.assertTrue(np.isclose(iq[0], np.complex64(0.0 + 1.0j)))
        self.assertTrue(np.isclose(iq[-1], np.complex64(1.0 + 0.0j)))

        eager = frame.load_iq("rx_raw_iq", mmap_mode=None, required=True)
        self.assertIsInstance(eager, np.ndarray)
        self.assertNotIsInstance(eager, np.memmap)
        np.testing.assert_array_equal(eager, iq)

    def test_optional_missing_artifact_returns_none(self):
        loader = DatasetLoader(self._build_bs())
        frame = loader.get_frame("bs0", schema.ROLE_BS_DOWNLINK_TX, 0)
        self.assertIsNone(frame.load_npy("rx_equalized_grid", required=False))

    def test_required_missing_artifact_raises(self):
        loader = DatasetLoader(self._build_bs())
        frame = loader.get_frame("bs0", schema.ROLE_BS_DOWNLINK_TX, 0)
        with self.assertRaisesRegex(MissingArtifactError, "not declared"):
            frame.load_npy("rx_equalized_grid", required=True)

    def test_unknown_major_version_rejected(self):
        root = self._build_bs()
        dataset_json = root / "dataset.json"
        manifest = _read_json(dataset_json)
        manifest["version"] = "2.0"
        _write_json(dataset_json, manifest)
        with self.assertRaisesRegex(SchemaVersionError, "Unsupported dataset major version"):
            DatasetLoader(root)

    def test_newer_minor_version_allowed_with_warning(self):
        root = self._build_bs()
        dataset_json = root / "dataset.json"
        manifest = _read_json(dataset_json)
        manifest["version"] = "1.9"
        _write_json(dataset_json, manifest)
        with warnings.catch_warnings(record=True) as captured:
            warnings.simplefilter("always")
            loader = DatasetLoader(root)
        self.assertTrue(any("minor version" in str(w.message) for w in captured))
        self.assertTrue(any(issue.code == "newer_minor_version" for issue in loader.validate().warnings))

    def test_frame_version_is_required_and_major_checked(self):
        with self.subTest("missing frame version"):
            root = self._build_bs()
            metadata_path = root / "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/metadata.json"
            metadata = _read_json(metadata_path)
            del metadata["version"]
            _write_json(metadata_path, metadata)
            with self.assertRaisesRegex(SchemaVersionError, "version must be a string"):
                DatasetLoader(root)

        with self.subTest("unknown frame major"):
            root = self._build_bs()
            metadata_path = root / "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/metadata.json"
            metadata = _read_json(metadata_path)
            metadata["version"] = "2.0"
            _write_json(metadata_path, metadata)
            with self.assertRaisesRegex(SchemaVersionError, "Unsupported frame major version"):
                DatasetLoader(root)

    def test_newer_frame_minor_version_allowed_with_warning(self):
        root = self._build_bs()
        metadata_path = root / "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/metadata.json"
        metadata = _read_json(metadata_path)
        metadata["version"] = "1.9"
        _write_json(metadata_path, metadata)
        with warnings.catch_warnings(record=True) as captured:
            warnings.simplefilter("always")
            loader = DatasetLoader(root)
        self.assertTrue(any("Frame minor version" in str(w.message) for w in captured))
        self.assertTrue(
            any(issue.code == "newer_frame_minor_version" for issue in loader.validate().warnings)
        )

    def test_duplicate_identity_rejected(self):
        root = self._build_bs()
        index_path = root / "index.jsonl"
        rows = _read_jsonl(index_path)
        rows.append(dict(rows[0]))
        _write_jsonl(index_path, rows)
        with self.assertRaisesRegex(DuplicateFrameError, "Duplicate frame identity"):
            DatasetLoader(root)

    def test_index_and_artifact_path_traversal_rejected(self):
        with self.subTest("index path escape"):
            root = self._build_bs()
            index_path = root / "index.jsonl"
            rows = _read_jsonl(index_path)
            rows[0]["path"] = "../escape/frame000000000"
            _write_jsonl(index_path, rows)
            with self.assertRaisesRegex(DatasetFormatError, "escapes dataset root"):
                DatasetLoader(root)
        with self.subTest("artifact path escape"):
            root = self._build_bs()
            metadata_path = root / "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/metadata.json"
            metadata = _read_json(metadata_path)
            metadata["artifacts"]["tx_bits"]["path"] = "../tx_bits.bin"
            _write_json(metadata_path, metadata)
            with self.assertRaisesRegex(DatasetFormatError, "inside frame directory"):
                DatasetLoader(root)

    def test_truncated_raw_iq_rejected(self):
        root = self._build_bs()
        iq_path = root / "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/tx_raw_iq.bin"
        raw = iq_path.read_bytes()
        iq_path.write_bytes(raw[:-1])
        with self.assertRaisesRegex(DatasetFormatError, "size mismatch"):
            DatasetLoader(root)

    def test_bit_validation_checks_later_chunks_without_full_file_load(self):
        root = self._build_bs()
        bit_path = root / "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/tx_bits.bin"
        bit_path.write_bytes((b"\x00\x01" * (512 * 1024)) + b"\x02")
        with self.assertRaisesRegex(DatasetFormatError, "only 0/1 bits"):
            DatasetLoader(root)

    def test_npy_metadata_dtype_or_shape_mismatch_rejected(self):
        root = self._build_ue()
        metadata_path = root / "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/metadata.json"
        metadata = _read_json(metadata_path)
        metadata["artifacts"]["rx_symbol_grid"]["dtype"] = "<f4"
        _write_json(metadata_path, metadata)
        with self.assertRaisesRegex(DatasetFormatError, "dtype mismatch"):
            DatasetLoader(root)

        root = self._build_ue()
        metadata_path = root / "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/metadata.json"
        metadata = _read_json(metadata_path)
        metadata["artifacts"]["rx_symbol_grid"]["shape"] = [N_SUBCARRIERS + 1, M_SYMBOLS]
        _write_json(metadata_path, metadata)
        with self.assertRaisesRegex(DatasetFormatError, "shape mismatch"):
            DatasetLoader(root)

    def test_rx_packet_ranges_are_validated(self):
        root = self._build_ue()
        metadata_path = root / "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/metadata.json"
        metadata = _read_json(metadata_path)
        metadata["rx_packets"] = [
            {
                "packet_sequence": 7,
                "flags": 0,
                "payload_offset": 0,
                "payload_size": 3,
            }
        ]
        _write_json(metadata_path, metadata)
        DatasetLoader(root)

        metadata["rx_packets"][0]["payload_size"] = 4
        _write_json(metadata_path, metadata)
        with self.assertRaisesRegex(DatasetFormatError, "payload range is invalid"):
            DatasetLoader(root)

    def test_config_snapshot_sha256_mismatch_rejected(self):
        root = self._build_bs()
        metadata_path = root / "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/metadata.json"
        metadata = _read_json(metadata_path)
        metadata["configs"][schema.ARTIFACT_CONFIG_BS_YAML]["sha256"] = "0" * 64
        _write_json(metadata_path, metadata)
        with self.assertRaisesRegex(DatasetFormatError, "sha256 mismatch"):
            DatasetLoader(root)

    def test_list_gaps_reports_index_hole_and_standard_events(self):
        root = self._build_bs()
        frames_root = root / "nodes/bs0/roles/bs_downlink_tx/frames"
        frame0 = frames_root / "frame000000000"
        frame2 = frames_root / "frame000000002"
        shutil.copytree(frame0, frame2)
        metadata2_path = frame2 / "metadata.json"
        metadata2 = _read_json(metadata2_path)
        metadata2["local_capture_index"] = 2
        _write_json(metadata2_path, metadata2)

        index_path = root / "index.jsonl"
        rows = _read_jsonl(index_path)
        row2 = dict(rows[0])
        row2["local_capture_index"] = 2
        row2["path"] = "nodes/bs0/roles/bs_downlink_tx/frames/frame000000002"
        rows.append(row2)
        _write_jsonl(index_path, rows)

        events_path = root / "events.jsonl"
        events = _read_jsonl(events_path)
        events.append(
            {
                "event": "recorder_queue_drop",
                "node_id": "bs0",
                "role": schema.ROLE_BS_DOWNLINK_TX,
                "local_capture_index": 1,
                "host_time_ns": 1785328496123999999,
                "queue_depth": 8,
            }
        )
        _write_jsonl(events_path, events)

        loader = DatasetLoader(root)
        gaps = loader.list_gaps(node_id="bs0", role=schema.ROLE_BS_DOWNLINK_TX)
        hole = [g for g in gaps if g.get("type") == "index_hole"]
        event = [g for g in gaps if g.get("type") == "event" and g.get("event") == "recorder_queue_drop"]
        self.assertEqual(len(hole), 1)
        self.assertEqual(hole[0]["local_capture_index"], 1)
        self.assertEqual(len(event), 1)


def _read_json(path: Path) -> dict:
    with path.open("r", encoding=schema.JSON_ENCODING) as f:
        return json.load(f)


def _write_json(path: Path, obj: dict) -> None:
    with path.open("w", encoding=schema.JSON_ENCODING) as f:
        json.dump(obj, f, ensure_ascii=False, allow_nan=False, indent=2)
        f.write("\n")


def _read_jsonl(path: Path) -> list[dict]:
    with path.open("r", encoding=schema.JSON_ENCODING) as f:
        return [json.loads(line) for line in f if line.strip()]


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding=schema.JSON_ENCODING) as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, allow_nan=False))
            f.write("\n")


if __name__ == "__main__":
    unittest.main()
