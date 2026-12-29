"""Lossless, post-capture Dataset storage. Radio writers keep producing v1.1.

v2.0 changes physical storage only. Frame metadata, sample bytes, processing
stages, recording status and recorder counters retain their original meaning.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile

import numpy as np

VERSION = "2.0"
MANIFEST = "storage.json"
OBJECTS = "objects"
CHUNK_BYTES = 4 * 1024 * 1024
BIT_NAMES = {"tx_bits", "tx_coded_bits", "rx_hard_bits"}


class StorageError(ValueError):
    """Missing, damaged or unsupported lossless storage."""


def _zstd():
    try:
        import zstandard
    except ImportError as exc:
        raise StorageError("Compressed datasets require: pip install zstandard>=0.22") from exc
    return zstandard


def digest(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _json(data):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise StorageError(f"Duplicate storage key: {key}")
            result[key] = value
        return result
    try:
        return json.loads(data, object_pairs_hook=pairs)
    except (ValueError, UnicodeError) as exc:
        raise StorageError(f"Invalid storage JSON: {exc}") from exc


def safe_path(root, name):
    if not isinstance(name, str) or not name or "\\" in name or ":" in name:
        raise StorageError(f"Invalid relative storage path: {name!r}")
    relative = PurePosixPath(name)
    if relative.is_absolute() or relative.as_posix() != name or any(p in ("..", ".") for p in name.split("/")):
        raise StorageError(f"Unsafe storage path: {name!r}")
    path = root.joinpath(*relative.parts)
    if not path.resolve().is_relative_to(root.resolve()):
        raise StorageError(f"Storage path escapes dataset: {name}")
    return path


def _count(value, name, maximum=None):
    if type(value) is not int or value < 0 or (maximum is not None and value > maximum):
        raise StorageError(f"Invalid {name}: {value!r}")
    return value


def _hash(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise StorageError("Invalid SHA-256")
    return value


def file_digest(path):
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while block := stream.read(CHUNK_BYTES):
            h.update(block)
            size += len(block)
    return size, h.hexdigest()


class DatasetStorage:
    def __init__(self, root, header=None):
        self.root = Path(root).resolve()
        header = _json((self.root / "dataset.json").read_bytes()) if header is None else header
        if header.get("version") != VERSION:
            raise StorageError("Unsupported compressed dataset version")
        reference = header.get("storage", {})
        if reference.get("path") != MANIFEST:
            raise StorageError("Missing storage manifest reference")
        encoded = (self.root / MANIFEST).read_bytes()
        if digest(encoded) != _hash(reference.get("sha256")):
            raise StorageError("storage.json SHA-256 mismatch")
        self.manifest = _json(encoded)
        if self.manifest.get("schema") != "openisac-lossless-storage" or self.manifest.get("version") != "1.0":
            raise StorageError("Unsupported storage schema/version")
        try:
            self.original_header = base64.b64decode(self.manifest["original_dataset_json"], validate=True)
        except (KeyError, ValueError) as exc:
            raise StorageError("Invalid original dataset manifest") from exc
        original = _json(self.original_header)
        if original.get("version") != "1.1" or original.get("status") == "recording":
            raise StorageError("Only finalized Dataset v1.1 can be compacted")
        expected = dict(original, version=VERSION, storage=reference)
        if header != expected:
            raise StorageError("Dataset header differs from the preserved original")
        self.files = self.manifest.get("files")
        if not isinstance(self.files, dict) or "dataset.json" not in self.files:
            raise StorageError("Missing original file inventory")
        for name, info in self.files.items():
            safe_path(self.root, name)
            if not isinstance(info, dict):
                raise StorageError(f"Invalid file entry: {name}")
            _count(info.get("raw_bytes"), "raw_bytes")
            _hash(info.get("raw_sha256"))
            kind = info.get("kind")
            if kind not in {"plain", "chunks", "header"} or (kind == "header") != (name == "dataset.json"):
                raise StorageError(f"Invalid storage kind: {name}")
            if kind == "chunks":
                chunks = info.get("chunks")
                if not isinstance(chunks, list):
                    raise StorageError(f"Missing chunks: {name}")
                total = 0
                for chunk in chunks:
                    size = _count(chunk.get("raw_bytes"), "chunk raw_bytes", CHUNK_BYTES)
                    if not size:
                        raise StorageError("Empty chunk")
                    total += size
                    _hash(chunk.get("raw_sha256"))
                    stored_hash = _hash(chunk.get("stored_sha256"))
                    if chunk.get("object") != f"{OBJECTS}/{stored_hash}":
                        raise StorageError("Invalid object reference")
                    safe_path(self.root, chunk["object"])
                    _count(chunk.get("stored_bytes"), "stored_bytes", CHUNK_BYTES)
                    if chunk.get("codec") not in {"none", "zstd"}:
                        raise StorageError("Unsupported codec")
                    if chunk.get("transform") not in {"none", "packbits-little"}:
                        raise StorageError("Unsupported transform/bit order")
                if total != info["raw_bytes"]:
                    raise StorageError(f"Chunk count/length mismatch: {name}")

    def _name(self, path):
        try:
            return Path(path).resolve().relative_to(self.root).as_posix()
        except ValueError as exc:
            raise StorageError("Artifact outside dataset") from exc

    def contains(self, path):
        return self._name(path) in self.files

    def is_chunked(self, path):
        return self.files.get(self._name(path), {}).get("kind") == "chunks"

    def _decode(self, chunk):
        path = safe_path(self.root, chunk["object"])
        if path.stat().st_size != chunk["stored_bytes"]:
            raise StorageError(f"Stored size mismatch: {path}")
        data = path.read_bytes()
        if digest(data) != chunk["stored_sha256"]:
            raise StorageError(f"Stored SHA-256 mismatch: {path}")
        size = chunk["raw_bytes"]
        packed = chunk["transform"] == "packbits-little"
        encoded_size = (size + 7) // 8 if packed else size
        if chunk["codec"] == "zstd":
            zstd = _zstd()
            try:
                if zstd.frame_content_size(data) != encoded_size:
                    raise StorageError("Zstd content size mismatch")
                data = zstd.ZstdDecompressor(max_window_size=CHUNK_BYTES).decompress(
                    data, max_output_size=encoded_size, allow_extra_data=False)
            except zstd.ZstdError as exc:
                raise StorageError(f"Zstd decompression failed: {path}") from exc
        if len(data) != encoded_size:
            raise StorageError("Decoded size mismatch")
        if packed:
            if size % 8 and data[-1] >> (size % 8):
                raise StorageError("Nonzero bit padding")
            data = np.unpackbits(np.frombuffer(data, dtype=np.uint8), bitorder="little", count=size).tobytes()
        if digest(data) != chunk["raw_sha256"]:
            raise StorageError(f"Restored chunk SHA-256 mismatch: {path}")
        return data

    def iter_bytes(self, path):
        name = self._name(path)
        if name not in self.files:
            raise StorageError(f"File absent from storage inventory: {name}")
        info = self.files[name]
        def blocks():
            if info["kind"] == "header":
                yield self.original_header
            elif info["kind"] == "chunks":
                for chunk in info["chunks"]:
                    yield self._decode(chunk)
            else:
                with safe_path(self.root, name).open("rb") as stream:
                    while block := stream.read(CHUNK_BYTES):
                        yield block
        h, size = hashlib.sha256(), 0
        for block in blocks():
            h.update(block)
            size += len(block)
            yield block
        if size != info["raw_bytes"] or h.hexdigest() != info["raw_sha256"]:
            raise StorageError(f"Restored file size/SHA-256 mismatch: {name}")

    def read_bytes(self, path):
        return b"".join(self.iter_bytes(path))

    def verify(self):
        # No cached verification: repeated checks also detect later disk damage.
        for name in self.files:
            for _ in self.iter_bytes(self.root / name):
                pass
        original = sum(f["raw_bytes"] for f in self.files.values())
        actual = sum(p.stat().st_size for p in self.root.rglob("*") if p.is_file())
        chunks = [c for f in self.files.values() for c in f.get("chunks", [])]
        return dict(verified=True, files=len(self.files), chunks=len(chunks),
                    unique_objects=len({c["object"] for c in chunks}),
                    original_bytes=original, stored_bytes=actual,
                    saved_fraction=1 - actual / original if original else 0)


def _destination(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination.exists() or destination.is_relative_to(source) or source.is_relative_to(destination):
        raise StorageError("Destination must be a new directory outside the source tree")
    destination.parent.mkdir(parents=True, exist_ok=True)
    return source, destination


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _discard_staging(staging, destination):
    # Only remove the exact temporary sibling made by this invocation.
    if staging.exists():
        if (staging.is_symlink() or staging.resolve().parent != destination.parent.resolve()
                or not staging.name.startswith(f".{destination.name}.partial-")):
            raise StorageError("Refusing cleanup outside the conversion staging directory")
        shutil.rmtree(staging)


def compact_dataset(source, destination, *, level=3):
    """Publish a verified copy atomically; never delete or rewrite source files."""
    from .DatasetLoader import DatasetLoader
    source, destination = _destination(source, destination)
    loader = DatasetLoader(source)
    if loader.manifest.get("version") != "1.1" or loader.manifest.get("status") not in {
        "complete", "complete_with_drops", "failed"
    }:
        raise StorageError("Stop recording first; compaction accepts finalized v1.1 only")
    artifact_paths, bit_paths = set(), set()
    for frame in loader.list_frames():
        for name, info in frame.metadata.get("artifacts", {}).items():
            path = (frame.path / info["path"]).resolve()
            artifact_paths.add(path)
            if name in BIT_NAMES:
                bit_paths.add(path)
    paths = sorted(p for p in source.rglob("*") if p.is_file())
    for path in source.rglob("*"):
        if path.is_symlink():
            raise StorageError(f"Symlink not supported: {path}")
    if (source / MANIFEST).exists() or (source / OBJECTS).exists():
        raise StorageError("Reserved storage paths already exist")
    total = sum(p.stat().st_size for p in paths)
    # Copy-on-write conversion needs free space for a full uncompressed copy,
    # index overhead, and temporary files even when observed ratios are good.
    required = total + max(64 * 1024 * 1024, total // 10)
    if shutil.disk_usage(destination.parent).free < required:
        raise StorageError(f"Insufficient conversion space: require {required} free bytes")
    compressor = _zstd().ZstdCompressor(level=level, write_checksum=True, write_content_size=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.partial-", dir=destination.parent))
    try:
        files = {}
        for path in paths:
            name = path.relative_to(source).as_posix()
            safe_path(staging, name)
            size, sha = file_digest(path)
            info = dict(raw_bytes=size, raw_sha256=sha)
            files[name] = info
            if name == "dataset.json":
                info["kind"] = "header"
            elif path not in artifact_paths:
                info["kind"] = "plain"
                target = safe_path(staging, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
            else:
                info.update(kind="chunks", chunks=[])
                # Preserve frame directories even when they contain only objects.
                safe_path(staging, name).parent.mkdir(parents=True, exist_ok=True)
                with path.open("rb") as stream:
                    while raw := stream.read(CHUNK_BYTES):
                        transform, encoded = "none", raw
                        if path in bit_paths:
                            bits = np.frombuffer(raw, dtype=np.uint8)
                            if np.any(bits > 1):
                                raise StorageError(f"Non-binary bit artifact: {path}")
                            encoded = np.packbits(bits, bitorder="little").tobytes()
                            transform = "packbits-little"
                        compressed = compressor.compress(encoded)
                        codec, stored = ("zstd", compressed) if len(compressed) < len(encoded) else ("none", encoded)
                        stored_sha = digest(stored)
                        object_name = f"{OBJECTS}/{stored_sha}"
                        target = safe_path(staging, object_name)
                        if target.exists():
                            if target.read_bytes() != stored:
                                raise StorageError("Object hash collision")
                        else:
                            _write(target, stored)
                        info["chunks"].append(dict(object=object_name, codec=codec, transform=transform,
                            raw_bytes=len(raw), raw_sha256=digest(raw), stored_bytes=len(stored), stored_sha256=stored_sha))
        original_header = (source / "dataset.json").read_bytes()
        manifest = dict(schema="openisac-lossless-storage", version="1.0", files=files,
                        original_dataset_json=base64.b64encode(original_header).decode("ascii"))
        encoded_manifest = json_bytes(manifest)
        _write(staging / MANIFEST, encoded_manifest)
        header = dict(_json(original_header), version=VERSION,
                      storage=dict(path=MANIFEST, sha256=digest(encoded_manifest)))
        _write(staging / "dataset.json", json_bytes(header))
        storage = DatasetStorage(staging)
        report = storage.verify()
        # Explicit byte comparisons, including metadata and original NPY headers.
        for name in files:
            with (source / name).open("rb") as original:
                for block in storage.iter_bytes(staging / name):
                    if original.read(len(block)) != block:
                        raise StorageError(f"Round-trip byte mismatch: {name}")
                if original.read(1):
                    raise StorageError(f"Source changed during compaction: {name}")
        if {p.relative_to(source).as_posix() for p in source.rglob("*") if p.is_file()} != set(files):
            raise StorageError("Source inventory changed during compaction")
        DatasetLoader(staging)
        staging.rename(destination)
        return dict(report, source=str(source), destination=str(destination), source_preserved=True,
                    byte_exact=True, conversion_required_free_bytes=required)
    finally:
        _discard_staging(staging, destination)


def restore_dataset(source, destination):
    source, destination = _destination(source, destination)
    storage = DatasetStorage(source)
    report = storage.verify()
    if shutil.disk_usage(destination.parent).free < report["original_bytes"] + 64 * 1024 * 1024:
        raise StorageError("Insufficient space to restore dataset")
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.partial-", dir=destination.parent))
    try:
        for name in storage.files:
            target = safe_path(staging, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                for block in storage.iter_bytes(source / name):
                    stream.write(block)
                stream.flush()
                os.fsync(stream.fileno())
            if file_digest(target) != (storage.files[name]["raw_bytes"], storage.files[name]["raw_sha256"]):
                raise StorageError(f"Restored disk file mismatch: {name}")
        from .DatasetLoader import DatasetLoader
        DatasetLoader(staging)
        staging.rename(destination)
        return dict(report, restored_to=str(destination), byte_exact=True)
    finally:
        _discard_staging(staging, destination)


def archive_dataset(source, destination, *, level=3):
    """Group like files across frames in a verified, standard tar.zst archive."""
    import tarfile
    from .DatasetLoader import DatasetLoader
    source, destination = _destination(source, destination)
    loader = DatasetLoader(source)
    if loader.manifest.get("status") not in {"complete", "complete_with_drops", "failed"}:
        raise StorageError("Stop recording before archiving")

    def inventory():
        paths = []
        for p in source.rglob("*"):
            if p.is_symlink() or not (p.is_dir() or p.is_file()):
                raise StorageError(f"Unsupported archive entry: {p}")
            if p.is_file():
                paths.append(p.relative_to(source).as_posix())
        def group(name):
            leaf = PurePosixPath(name).name
            if leaf in {"sensing_channel_pre_mti.npy", "sensing_channel_post_mti.npy"}:
                leaf = "sensing_channel_mti"
            return leaf, name
        return sorted(paths, key=group)

    names = inventory()
    # Adjacent metadata and plan entries share the compressor window. Leave
    # logical files separate on extraction, even if the inputs were hard links.
    compressor = _zstd().ZstdCompressor(level=level, write_checksum=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        archive = Path(tmp) / "recording.tar.zst"
        with archive.open("xb") as raw, compressor.stream_writer(raw) as compressed:
            with tarfile.open(fileobj=compressed, mode="w|", dereference=True) as tar:
                for name in names:
                    tar.add(safe_path(source, name), arcname=name, recursive=False)
        total = 0
        with archive.open("rb") as raw, _zstd().ZstdDecompressor().stream_reader(raw) as decoded:
            with tarfile.open(fileobj=decoded, mode="r|") as tar:
                for name in names:
                    member = tar.next()
                    if member is None or not member.isfile() or member.name != name:
                        raise StorageError(f"Archive entry mismatch: {name}")
                    with safe_path(source, name).open("rb") as original, tar.extractfile(member) as data:
                        while block := data.read(CHUNK_BYTES):
                            total += len(block)
                            if original.read(len(block)) != block:
                                raise StorageError(f"Archive byte mismatch: {name}")
                        if original.read(1):
                            raise StorageError(f"Source changed during archiving: {name}")
                if tar.next() is not None:
                    raise StorageError("Unexpected archive entry")
            while decoded.read(CHUNK_BYTES):
                pass  # Consume the Zstd checksum.
        if inventory() != names:
            raise StorageError("Source inventory changed during archiving")
        stored = archive.stat().st_size
        if destination.exists():
            raise StorageError("Archive destination already exists")
        archive.rename(destination)
    return dict(byte_exact=True, files=len(names), original_bytes=total, stored_bytes=stored)
