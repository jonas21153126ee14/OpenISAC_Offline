"""Byte-exact storage tests, including corruptions a size-only check misses."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from offline import DatasetLoader, ArtifactValidationError, SchemaVersionError
from offline.Storage import (DatasetStorage, StorageError, compact_dataset,
                             restore_dataset, digest, json_bytes, CHUNK_BYTES)
import check_recording


def fixture(root, *, bit_count=17):
    root.mkdir()
    (root / "configs").mkdir()
    cfg = b"uplink:\n  enabled: false\nsensing:\n  bi_enabled: false\n"
    for name in ("BS.yaml", "UE.yaml"):
        (root / "configs" / name).write_bytes(cfg)
    (root / "dataset.json").write_text(json.dumps(dict(schema="openisac-offline-dataset",
        version="1.1", dataset_id="fixture", status="complete", nodes=["bs0"], profile="communication_full")))
    (root / "events.jsonl").write_bytes(b'{"event":"test","host_time_ns":23}\n')
    (root / "recorder_stats.json").write_text(json.dumps(dict(frames_committed=2,
        frames_dropped_queue_full=0, writer_failures=0, events_dropped_queue_full=0, frames_not_submitted=0)))
    (root / "note.txt").write_bytes(b"Preserve arbitrary auxiliary files\r\n")
    index = []
    # IEEE bit patterns, including distinct NaNs, infinities and signed zero.
    words = np.array([0, 0x80000000, 0x7fc00001, 0x7fc0abcd,
                      0x7f800000, 0xff800000, 0x3f800000, 0xbf800000], dtype="<u4")
    for number in range(2):
        relative = f"nodes/bs0/roles/bs_downlink_tx/frames/frame{number:09}"
        frame = root / relative
        frame.mkdir(parents=True)
        (frame / "tx_raw_iq.bin").write_bytes(words.tobytes())
        np.save(frame / "tx_symbol_grid.npy", np.tile(words.view("<c8"), (8, 1)))
        bits = np.random.default_rng(17).integers(0, 2, bit_count, dtype=np.uint8)
        (frame / "tx_bits.bin").write_bytes(bits.tobytes())
        (frame / "tx_payload.bin").write_bytes(bytes(range(256)))
        (frame / "empty.bin").write_bytes(b"")
        art = dict(tx_raw_iq=dict(path="tx_raw_iq.bin", dtype="<f4-iq-interleaved", sample_count=4, shape=[8]),
            tx_symbol_grid=dict(path="tx_symbol_grid.npy", dtype="<c8", shape=[8, 4], axes=["subcarrier", "ofdm_symbol"]),
            tx_bits=dict(path="tx_bits.bin", dtype="|u1", shape=[bit_count]),
            tx_payload=dict(path="tx_payload.bin", dtype="|u1", shape=[256]),
            empty=dict(path="empty.bin", dtype="|u1", shape=[0]))
        meta = dict(schema="openisac-offline-frame", version="1.1", status="complete",
            dataset_id="fixture", node_id="bs0", role="bs_downlink_tx", link_direction="downlink",
            local_capture_index=number, record_kind="communication_frame", ofdm=dict(fft_size=8, num_symbols=4),
            identity={k: number for k in ("air_frame_seq", "frame_start_symbol_index", "radio_time_ns",
                                         "first_sample_index", "generation", "host_time_ns")},
            artifacts=art, configs={k:dict(path=f"../../../../../../configs/{k}", sha256=digest(cfg))
                                    for k in ("BS.yaml", "UE.yaml")})
        (frame / "metadata.json").write_bytes(json_bytes(meta))
        index.append(dict(node_id="bs0", role="bs_downlink_tx", local_capture_index=number, path=relative))
    (root / "index.jsonl").write_bytes(b"".join(json_bytes(x) for x in index))
    return root


def hashes(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


class LosslessStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.source = fixture(self.base / "source")
        self.target = self.base / "compact"

    def test_archive_exact(self):
        import tarfile
        import zstandard
        from offline.Storage import archive_dataset
        report = archive_dataset(self.source, self.target)
        self.assertTrue(report["byte_exact"])
        with self.target.open("rb") as stream, zstandard.ZstdDecompressor().stream_reader(stream) as decoded:
            with tarfile.open(fileobj=decoded, mode="r|") as tar:
                actual = {m.name: digest(tar.extractfile(m).read()) for m in tar}
        self.assertEqual(actual, hashes(self.source))
        with self.assertRaises(StorageError):
            archive_dataset(self.source, self.target)

    def pack(self):
        return compact_dataset(self.source, self.target)

    def edit_manifest(self, action):
        path = self.target / "storage.json"
        manifest = json.loads(path.read_bytes())
        action(manifest)
        data = json_bytes(manifest)
        path.write_bytes(data)
        header_path = self.target / "dataset.json"
        header = json.loads(header_path.read_bytes())
        header["storage"]["sha256"] = digest(data)
        header_path.write_bytes(json_bytes(header))

    def test_roundtrip_every_file_ieee_bits_and_legacy_loader(self):
        before = hashes(self.source)
        legacy = DatasetLoader(self.source)
        report = self.pack()
        self.assertTrue(report["byte_exact"])
        self.assertEqual(before, hashes(self.source))
        compact = DatasetLoader(self.target)
        self.assertTrue(compact.storage_integrity["verified"])
        for a, b in zip(legacy.list_frames(), compact.list_frames()):
            self.assertEqual(a.metadata, b.metadata)
            self.assertEqual(a.load_iq("tx_raw_iq").tobytes(), b.load_iq("tx_raw_iq").tobytes())
            self.assertEqual(a.load_npy("tx_symbol_grid").tobytes(), b.load_npy("tx_symbol_grid").tobytes())
            self.assertEqual(a.load_bytes("tx_bits"), b.load_bytes("tx_bits"))
            self.assertEqual(b.load_bytes("empty"), b"")
        restored = self.base / "restored"
        restore_dataset(self.target, restored)
        self.assertEqual(before, hashes(restored))

    def test_dedup_and_odd_bit_length(self):
        report = self.pack()
        self.assertLess(report["unique_objects"], report["chunks"])
        storage = DatasetStorage(self.target)
        info = next(v for k, v in storage.files.items() if k.endswith("tx_bits.bin"))
        chunk = info["chunks"][0]
        self.assertEqual(chunk["transform"], "packbits-little")
        self.assertEqual(chunk["raw_bytes"], 17)
        self.assertEqual(chunk["stored_bytes"], 3)

    def test_multichunk_bits_and_short_final_chunk(self):
        source = fixture(self.base / "large", bit_count=CHUNK_BYTES + 17)
        compact_dataset(source, self.target)
        storage = DatasetStorage(self.target)
        key = next(k for k in storage.files if k.endswith("tx_bits.bin"))
        self.assertEqual(len(storage.files[key]["chunks"]), 2)
        self.assertEqual(storage.read_bytes(self.target / key), (source / key).read_bytes())
        DatasetLoader(self.target)

    def test_corruption_truncation_missing_object(self):
        self.pack()
        path = next((self.target / "objects").iterdir())
        original = path.read_bytes()
        for damaged in (bytes([original[0] ^ 1]) + original[1:], original[:-1], None):
            with self.subTest(damaged=damaged is None):
                if damaged is None:
                    path.unlink()
                else:
                    path.write_bytes(damaged)
                with self.assertRaises((StorageError, OSError)):
                    DatasetStorage(self.target).verify()
                with self.assertRaises(ArtifactValidationError):
                    DatasetLoader(self.target, validate=False)
                path.write_bytes(original)

    def test_raw_hash_is_checked(self):
        self.pack()
        def change(manifest):
            next(v for v in manifest["files"].values() if v["kind"] == "chunks" and v["chunks"])["chunks"][0]["raw_sha256"] = "0" * 64
        self.edit_manifest(change)
        with self.assertRaises(StorageError):
            DatasetStorage(self.target).verify()

    def test_reordered_valid_chunks_fail_whole_file_hash(self):
        frame = next(self.source.rglob("metadata.json")).parent
        payload = b"A" * CHUNK_BYTES + b"B" * 19
        (frame / "tx_payload.bin").write_bytes(payload)
        metadata = json.loads((frame / "metadata.json").read_bytes())
        metadata["artifacts"]["tx_payload"]["shape"] = [len(payload)]
        (frame / "metadata.json").write_bytes(json_bytes(metadata))
        self.pack()
        def change(manifest):
            next(v for v in manifest["files"].values() if len(v.get("chunks", [])) == 2)["chunks"].reverse()
        self.edit_manifest(change)
        with self.assertRaisesRegex(StorageError, "Restored file"):
            DatasetStorage(self.target).verify()

    def test_nonzero_bit_padding_rejected_even_with_new_stored_hash(self):
        self.pack()
        def change(manifest):
            chunk = next(v for k, v in manifest["files"].items() if k.endswith("tx_bits.bin"))["chunks"][0]
            data = bytearray((self.target / chunk["object"]).read_bytes())
            data[-1] |= 128
            sha = digest(data)
            chunk.update(object=f"objects/{sha}", stored_sha256=sha)
            (self.target / chunk["object"]).write_bytes(data)
        self.edit_manifest(change)
        with self.assertRaisesRegex(StorageError, "padding"):
            DatasetStorage(self.target).verify()

    def test_staging_directories_are_not_discovered(self):
        from offline_analysis_common import discover_dataset_roots
        fixture(self.base / ".incomplete.partial-123")
        self.assertEqual(discover_dataset_roots(self.base), [self.source.resolve()])

    def test_manifest_and_plain_metadata_corruption(self):
        self.pack()
        path = self.target / "storage.json"
        data = path.read_bytes()
        path.write_bytes(data + b" ")
        with self.assertRaises(StorageError):
            DatasetStorage(self.target)
        path.write_bytes(data)
        path = next(self.target.rglob("metadata.json"))
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaises(ArtifactValidationError):
            DatasetLoader(self.target)

    def test_unknown_codec_and_path_escape_rejected(self):
        self.pack()
        original = (self.target / "storage.json").read_bytes()
        for field, value in (("codec", "unknown"), ("object", "../outside"), ("transform", "round-float")):
            (self.target / "storage.json").write_bytes(original)
            def change(manifest):
                next(v for v in manifest["files"].values() if v.get("chunks"))["chunks"][0][field] = value
            self.edit_manifest(change)
            with self.assertRaises(StorageError):
                DatasetStorage(self.target)

    def test_failed_conversion_preserves_source_and_no_destination(self):
        before = hashes(self.source)
        with patch.object(DatasetStorage, "verify", side_effect=StorageError("injected")):
            with self.assertRaises(StorageError):
                self.pack()
        self.assertEqual(before, hashes(self.source))
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.base.glob("*.partial-*")), [])

    def test_refuse_active_recording_overwrite_and_nested_destination(self):
        for destination in (self.source, self.source / "compact"):
            with self.assertRaises(StorageError):
                compact_dataset(self.source, destination)
        path = self.source / "dataset.json"
        meta = json.loads(path.read_bytes())
        meta["status"] = "recording"
        path.write_bytes(json_bytes(meta))
        with self.assertRaises(StorageError):
            self.pack()

    def test_new_major_requires_explicit_loader_support(self):
        self.pack()
        # The v1 loader's existing major-version guard must reject v2.
        with patch("offline.DatasetLoader.STORAGE_VERSION", "unsupported"):
            with self.assertRaises(SchemaVersionError):
                DatasetLoader(self.target)

    def test_health_checks_preserved_and_corruption_reported(self):
        with patch.object(check_recording, "live_message"):
            before = check_recording.inspect_recording(self.source)
            self.pack()
            after = check_recording.inspect_recording(self.target)
            self.assertEqual(before["health_ok"], after["health_ok"])
            self.assertTrue(after["health_ok"])
            stats = self.target / "recorder_stats.json"
            stats.write_bytes(stats.read_bytes() + b" ")
            corrupt = check_recording.inspect_recording(self.target)
            self.assertFalse(corrupt["health_ok"])
            self.assertEqual(corrupt["errors"][0]["code"], "dataset_load_error")

    def test_recording_losses_are_not_repaired_by_compaction(self):
        path = self.source / "recorder_stats.json"
        stats = json.loads(path.read_bytes())
        stats["frames_dropped_queue_full"] = 1
        path.write_bytes(json_bytes(stats))
        header = self.source / "dataset.json"
        meta = json.loads(header.read_bytes())
        meta["status"] = "complete_with_drops"
        header.write_bytes(json_bytes(meta))
        self.pack()
        with patch.object(check_recording, "live_message"):
            result = check_recording.inspect_recording(self.target)
        self.assertFalse(result["health_ok"])
        self.assertTrue(any(e["code"] == "recorder_loss" for e in result["errors"]))


if __name__ == "__main__":
    unittest.main()
