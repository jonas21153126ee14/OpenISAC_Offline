"""Dataset loader and validator for OpenISAC Offline Dataset v1."""

from __future__ import annotations

import hashlib
import io
import json
import math
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

import numpy as np

from . import schema
from .Storage import DatasetStorage, StorageError, VERSION as STORAGE_VERSION

_FRAME_DIR_RE = re.compile(r"^frame([0-9]{9})$")
_SUPPORTED_MAJOR = schema.major_version(schema.DATASET_VERSION)
_SUPPORTED_MINOR = int(schema.DATASET_VERSION.split(".", 1)[1])
_SUPPORTED_FRAME_MAJOR = schema.major_version(schema.FRAME_VERSION)
_SUPPORTED_FRAME_MINOR = int(schema.FRAME_VERSION.split(".", 1)[1])
_BIT_VALIDATION_CHUNK_BYTES = 1024 * 1024
_IDENTITY_REQUIRED_KEYS = (
    "air_frame_seq",
    "frame_start_symbol_index",
    "radio_time_ns",
    "first_sample_index",
    "generation",
    "host_time_ns",
)
_STANDARD_GAP_EVENTS = frozenset(
    {
        "recorder_queue_drop",
        "writer_error",
        "tx_blank_frame",
        "tx_partial_send",
        "tx_frame_skip",
        "rx_overflow",
        "rx_partial_frame",
        "pairing_miss",
        "generation_reset",
        "stream_restart",
        "pre_sync_capture_gap",
        "recorder_shutdown_drain_failed",
    }
)
_BIT_ARTIFACT_KEYS = frozenset({"tx_bits", "tx_coded_bits", "rx_hard_bits"})


class OfflineDatasetError(Exception):
    """Base error for offline dataset loading."""


class DatasetFormatError(OfflineDatasetError):
    """Raised when dataset content violates the contract."""


class SchemaVersionError(DatasetFormatError):
    """Raised when schema or version is unsupported."""


class MissingArtifactError(OfflineDatasetError):
    """Raised when a required artifact is not declared or missing."""


class ArtifactValidationError(DatasetFormatError):
    """Raised when artifact metadata or content is invalid."""


class DuplicateFrameError(DatasetFormatError):
    """Raised when duplicate frame identity exists in index."""


@dataclass(frozen=True)
class ValidationIssue:
    severity: str
    code: str
    message: str
    path: Optional[str] = None


@dataclass
class ValidationReport:
    issues: list[ValidationIssue] = field(default_factory=list)

    def add(self, severity: str, code: str, message: str, path: Optional[str] = None) -> None:
        self.issues.append(ValidationIssue(severity=severity, code=code, message=message, path=path))

    @property
    def errors(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity == "error"]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity == "warning"]

    @property
    def has_errors(self) -> bool:
        return bool(self.errors)


@dataclass(frozen=True)
class OfflineFrame:
    path: Path
    index_entry: Dict[str, Any]
    metadata: Dict[str, Any]
    storage: Optional[DatasetStorage] = field(default=None, repr=False, compare=False)

    @property
    def identity(self) -> Dict[str, Any]:
        return dict(self.metadata.get("identity", {}))

    def has_artifact(self, name: str) -> bool:
        artifacts = self.metadata.get("artifacts", {})
        return isinstance(artifacts, dict) and name in artifacts

    def artifact_info(self, name: str) -> Optional[Dict[str, Any]]:
        artifacts = self.metadata.get("artifacts", {})
        if not isinstance(artifacts, dict):
            return None
        info = artifacts.get(name)
        if info is None or not isinstance(info, dict):
            return None
        return dict(info)

    def _get_artifact_info_required(self, name: str, required: bool) -> Optional[Dict[str, Any]]:
        info = self.artifact_info(name)
        if info is None:
            if required:
                raise MissingArtifactError(f"Artifact '{name}' is not declared in metadata")
            return None
        return info

    def _artifact_path(self, name: str, info: Dict[str, Any]) -> Path:
        rel_path = info.get("path")
        if not isinstance(rel_path, str) or not rel_path:
            raise ArtifactValidationError(f"Artifact '{name}' has invalid path metadata")
        if Path(rel_path).is_absolute():
            raise ArtifactValidationError(f"Artifact '{name}' path must be relative: {rel_path}")
        artifact_path = (self.path / rel_path).resolve()
        frame_root = self.path.resolve()
        if not _is_within(artifact_path, frame_root):
            raise ArtifactValidationError(f"Artifact '{name}' path escapes frame directory: {rel_path}")
        if not artifact_path.exists() and not (self.storage and self.storage.contains(artifact_path)):
            raise MissingArtifactError(f"Artifact '{name}' declared but missing: {rel_path}")
        return artifact_path

    def load_npy(self, name: str, mmap_mode: str = "r", required: bool = False) -> Optional[np.ndarray]:
        info = self._get_artifact_info_required(name, required=required)
        if info is None:
            return None
        path = self._artifact_path(name, info)
        if self.storage:
            # Compressed objects cannot be memory-mapped. Only the requested
            # artifact is materialized in RAM, with no full-dataset disk cache.
            return np.load(io.BytesIO(self.storage.read_bytes(path)), allow_pickle=False)
        return np.load(path, mmap_mode=mmap_mode, allow_pickle=False)

    def load_bytes(self, name: str, required: bool = False) -> Optional[bytes]:
        info = self._get_artifact_info_required(name, required=required)
        if info is None:
            return None
        path = self._artifact_path(name, info)
        return self.storage.read_bytes(path) if self.storage else path.read_bytes()

    def load_iq(
        self,
        name: str,
        mmap_mode: Optional[str] = "r",
        required: bool = False,
    ) -> Optional[np.ndarray]:
        info = self._get_artifact_info_required(name, required=required)
        if info is None:
            return None
        path = self._artifact_path(name, info)
        sample_count = info.get("sample_count")
        if not isinstance(sample_count, int) or sample_count < 0:
            raise ArtifactValidationError(f"Artifact '{name}' must declare non-negative integer sample_count")
        expected_size = sample_count * 2 * np.dtype(schema.FLOAT32_LE).itemsize
        raw = self.storage.read_bytes(path) if self.storage else None
        actual_size = len(raw) if raw is not None else path.stat().st_size
        if actual_size != expected_size:
            raise ArtifactValidationError(
                f"Artifact '{name}' size mismatch: expected {expected_size} bytes, got {actual_size} bytes"
            )
        # The external format is explicitly two adjacent little-endian float32
        # values (I, Q), which is exactly NumPy's <c8 storage contract.  Mapping
        # it as <c8 preserves lazy, file-backed access without relying on the
        # in-memory representation of C++ std::complex<float>.
        complex_dtype = np.dtype(schema.COMPLEX64_LE)
        if sample_count == 0:
            return np.empty(0, dtype=complex_dtype)
        if raw is not None:
            return np.frombuffer(raw, dtype=complex_dtype, count=sample_count)
        if mmap_mode is None:
            iq = np.fromfile(path, dtype=complex_dtype, count=sample_count)
            if iq.size != sample_count:
                raise ArtifactValidationError(f"Artifact '{name}' has invalid interleaved IQ sample count")
            return iq
        return np.memmap(
            path,
            dtype=complex_dtype,
            mode=mmap_mode,
            shape=(sample_count,),
        )


class DatasetLoader:
    """Load and validate OpenISAC Offline Dataset."""

    def __init__(self, root: Path | str, validate: bool = True):
        self.root = Path(root).resolve()
        self._manifest: Dict[str, Any] = {}
        self._index_entries: list[Dict[str, Any]] = []
        self._events: list[Dict[str, Any]] = []
        self._frames_by_identity: dict[tuple[str, str, int], OfflineFrame] = {}
        self._report = ValidationReport()
        self._validated = False
        self.storage: Optional[DatasetStorage] = None
        self.storage_integrity: Optional[Dict[str, Any]] = None
        self._load()
        self._validated = True
        if validate and self._report.has_errors:
            raise self._raise_from_report()

    @property
    def manifest(self) -> Dict[str, Any]:
        return dict(self._manifest)

    def validate(self) -> ValidationReport:
        return self._report

    def list_nodes(self) -> list[str]:
        nodes = set()
        manifest_nodes = self._manifest.get("nodes")
        if isinstance(manifest_nodes, list):
            nodes.update(node for node in manifest_nodes if isinstance(node, str))
        for entry in self._index_entries:
            node_id = entry.get("node_id")
            if isinstance(node_id, str):
                nodes.add(node_id)
        return sorted(nodes)

    def list_roles(self, node_id: Optional[str] = None) -> list[str]:
        roles = set()
        for entry in self._index_entries:
            if node_id is not None and entry.get("node_id") != node_id:
                continue
            role = entry.get("role")
            if isinstance(role, str):
                roles.add(role)
        return sorted(roles)

    def list_frames(self, node_id: Optional[str] = None, role: Optional[str] = None) -> list[OfflineFrame]:
        frames = []
        for key, frame in self._frames_by_identity.items():
            frame_node_id, frame_role, _ = key
            if node_id is not None and frame_node_id != node_id:
                continue
            if role is not None and frame_role != role:
                continue
            frames.append(frame)
        return sorted(frames, key=lambda f: int(f.index_entry["local_capture_index"]))

    def get_frame(self, node_id: str, role: str, local_capture_index: int) -> OfflineFrame:
        key = (node_id, role, local_capture_index)
        frame = self._frames_by_identity.get(key)
        if frame is None:
            raise DatasetFormatError(f"Frame not found: node_id={node_id}, role={role}, local_capture_index={local_capture_index}")
        return frame

    def iter_events(self) -> Iterator[Dict[str, Any]]:
        for event in self._events:
            yield dict(event)

    def list_gaps(self, node_id: Optional[str] = None, role: Optional[str] = None) -> list[Dict[str, Any]]:
        gaps: list[Dict[str, Any]] = []
        grouped: dict[tuple[str, str], list[int]] = {}
        for frame in self.list_frames(node_id=node_id, role=role):
            key = (frame.index_entry["node_id"], frame.index_entry["role"])
            grouped.setdefault(key, []).append(frame.index_entry["local_capture_index"])

        for (entry_node_id, entry_role), indices in sorted(grouped.items()):
            if not indices:
                continue
            sorted_indices = sorted(indices)
            start = sorted_indices[0]
            end = sorted_indices[-1]
            existing = set(sorted_indices)
            for missing_index in range(start, end + 1):
                if missing_index not in existing:
                    gaps.append(
                        {
                            "type": "index_hole",
                            "node_id": entry_node_id,
                            "role": entry_role,
                            "local_capture_index": missing_index,
                        }
                    )

        for event in self._events:
            event_name = event.get("event")
            if event_name not in _STANDARD_GAP_EVENTS:
                continue
            event_node = event.get("node_id")
            event_role = event.get("role")
            if node_id is not None and event_node != node_id:
                continue
            if role is not None and event_role != role:
                continue
            gaps.append({"type": "event", **event})
        return gaps

    def _load(self) -> None:
        self._manifest = self._load_manifest()
        self._index_entries = self._load_jsonl_objects(self.root / "index.jsonl", "index.jsonl")
        self._events = self._load_jsonl_objects(self.root / "events.jsonl", "events.jsonl")
        self._build_frames()

    def _load_manifest(self) -> Dict[str, Any]:
        manifest_path = self.root / "dataset.json"
        if not manifest_path.exists():
            raise DatasetFormatError(f"Missing dataset manifest: {manifest_path}")
        try:
            manifest = json.loads(manifest_path.read_text(encoding=schema.JSON_ENCODING))
        except json.JSONDecodeError as exc:
            raise DatasetFormatError(f"dataset.json is not valid JSON: {exc}") from exc
        if not isinstance(manifest, dict):
            raise DatasetFormatError("dataset.json must be a JSON object")

        if manifest.get("schema") != schema.DATASET_SCHEMA:
            raise SchemaVersionError(
                f"Unsupported dataset schema: expected '{schema.DATASET_SCHEMA}', got {manifest.get('schema')!r}"
            )
        version = manifest.get("version")
        if not isinstance(version, str):
            raise SchemaVersionError("dataset.json version must be a string")
        try:
            major, minor = _parse_version(version)
        except ValueError as exc:
            raise SchemaVersionError(str(exc)) from exc
        if version == STORAGE_VERSION:
            try:
                self.storage = DatasetStorage(self.root, manifest)
                self.storage_integrity = self.storage.verify()
            except (StorageError, OSError, KeyError, TypeError) as exc:
                raise ArtifactValidationError(f"Lossless storage validation failed: {exc}") from exc
            return manifest
        if major != _SUPPORTED_MAJOR:
            raise SchemaVersionError(
                f"Unsupported dataset major version {major}, supported major is {_SUPPORTED_MAJOR}"
            )
        if minor > _SUPPORTED_MINOR:
            message = (
                f"Dataset minor version {version} is newer than supported {schema.DATASET_VERSION}; "
                "loading with forward-compatible assumptions."
            )
            warnings.warn(message, stacklevel=2)
            self._report.add(
                "warning",
                "newer_minor_version",
                message,
                path=str(manifest_path),
            )
        return manifest

    def _load_jsonl_objects(self, path: Path, label: str) -> list[Dict[str, Any]]:
        if not path.exists():
            raise DatasetFormatError(f"Missing {label}: {path}")
        rows: list[Dict[str, Any]] = []
        with path.open("r", encoding=schema.JSON_ENCODING) as f:
            for lineno, line in enumerate(f, start=1):
                text = line.strip()
                if not text:
                    continue
                try:
                    obj = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise DatasetFormatError(f"{label}:{lineno} is not valid JSON: {exc}") from exc
                if not isinstance(obj, dict):
                    raise DatasetFormatError(f"{label}:{lineno} must be a JSON object")
                rows.append(obj)
        return rows

    def _build_frames(self) -> None:
        identities_seen: set[tuple[str, str, int]] = set()
        for entry in self._index_entries:
            try:
                frame = self._build_frame_from_index_entry(entry)
            except DatasetFormatError as exc:
                if isinstance(exc, SchemaVersionError):
                    code = "schema_version"
                elif isinstance(exc, ArtifactValidationError):
                    code = "artifact_validation"
                else:
                    code = "invalid_index_entry"
                self._report.add("error", code, str(exc))
                continue
            identity_key = (
                frame.index_entry["node_id"],
                frame.index_entry["role"],
                frame.index_entry["local_capture_index"],
            )
            if identity_key in identities_seen:
                duplicate_message = (
                    "Duplicate frame identity in index: "
                    f"node_id={identity_key[0]}, role={identity_key[1]}, local_capture_index={identity_key[2]}"
                )
                self._report.add("error", "duplicate_frame_identity", duplicate_message)
                continue
            identities_seen.add(identity_key)
            self._frames_by_identity[identity_key] = frame

    def _build_frame_from_index_entry(self, entry: Dict[str, Any]) -> OfflineFrame:
        node_id = entry.get("node_id")
        role = entry.get("role")
        local_capture_index = entry.get("local_capture_index")
        rel_path = entry.get("path")

        if not isinstance(node_id, str) or not node_id:
            raise DatasetFormatError("index entry missing non-empty node_id")
        if not isinstance(role, str) or not role:
            raise DatasetFormatError("index entry missing non-empty role")
        if not isinstance(local_capture_index, int) or local_capture_index < 0:
            raise DatasetFormatError("index entry local_capture_index must be a non-negative integer")
        frame_dir = _safe_resolve_relative(
            rel_path,
            base=self.root,
            dataset_root=self.root,
            label="index path",
        )
        if ".partial" in frame_dir.name:
            raise DatasetFormatError(f"index must not contain partial frame directory: {frame_dir.name}")
        if not frame_dir.is_dir():
            raise DatasetFormatError(f"index frame directory does not exist: {frame_dir}")

        frame_name_match = _FRAME_DIR_RE.fullmatch(frame_dir.name)
        if frame_name_match is None:
            raise DatasetFormatError(f"invalid frame directory name: {frame_dir.name}")
        frame_index_from_name = int(frame_name_match.group(1))
        if frame_index_from_name != local_capture_index:
            raise DatasetFormatError(
                f"frame directory index mismatch: directory={frame_index_from_name}, index={local_capture_index}"
            )

        metadata_path = frame_dir / schema.ARTIFACT_METADATA_JSON
        if not metadata_path.exists():
            raise DatasetFormatError(f"missing metadata.json: {metadata_path}")
        metadata = _load_json_object(metadata_path, "metadata.json")
        self._validate_frame_metadata(metadata=metadata, metadata_path=metadata_path, entry=entry)
        self._validate_artifacts(frame_dir=frame_dir, metadata=metadata)
        return OfflineFrame(path=frame_dir, index_entry=dict(entry), metadata=metadata, storage=self.storage)

    def _validate_frame_metadata(self, metadata: Dict[str, Any], metadata_path: Path, entry: Dict[str, Any]) -> None:
        if metadata.get("schema") != schema.FRAME_SCHEMA:
            raise DatasetFormatError(f"{metadata_path} has invalid schema: {metadata.get('schema')!r}")
        version = metadata.get("version")
        if not isinstance(version, str):
            raise SchemaVersionError(f"{metadata_path} version must be a string")
        try:
            major, minor = _parse_version(version)
        except ValueError as exc:
            raise SchemaVersionError(f"{metadata_path} {exc}") from exc
        if major != _SUPPORTED_FRAME_MAJOR:
            raise SchemaVersionError(
                f"Unsupported frame major version {major} in {metadata_path}, "
                f"supported major is {_SUPPORTED_FRAME_MAJOR}"
            )
        if minor > _SUPPORTED_FRAME_MINOR:
            message = (
                f"Frame minor version {version} in {metadata_path} is newer than "
                f"supported {schema.FRAME_VERSION}; loading with forward-compatible assumptions."
            )
            warnings.warn(message, stacklevel=2)
            self._report.add(
                "warning",
                "newer_frame_minor_version",
                message,
                path=str(metadata_path),
            )
        if metadata.get("status") != schema.FRAME_STATUS_COMPLETE:
            raise DatasetFormatError(f"{metadata_path} status must be '{schema.FRAME_STATUS_COMPLETE}'")

        expected_dataset_id = self._manifest.get("dataset_id")
        if metadata.get("dataset_id") != expected_dataset_id:
            raise DatasetFormatError(
                f"{metadata_path} dataset_id mismatch: {metadata.get('dataset_id')!r} != {expected_dataset_id!r}"
            )
        if metadata.get("node_id") != entry.get("node_id"):
            raise DatasetFormatError(
                f"{metadata_path} node_id mismatch: {metadata.get('node_id')!r} != {entry.get('node_id')!r}"
            )
        if metadata.get("role") != entry.get("role"):
            raise DatasetFormatError(
                f"{metadata_path} role mismatch: {metadata.get('role')!r} != {entry.get('role')!r}"
            )
        role = metadata.get("role")
        if not schema.is_standard_role(role):
            raise DatasetFormatError(f"{metadata_path} has non-standard role: {role!r}")
        link_direction = metadata.get("link_direction")
        if link_direction not in schema.LINK_DIRECTIONS:
            raise DatasetFormatError(
                f"{metadata_path} has invalid link_direction: {link_direction!r}"
            )
        expected_direction = schema.expected_link_direction(role)
        if link_direction != expected_direction:
            raise DatasetFormatError(
                f"{metadata_path} role {role!r} requires link_direction "
                f"{expected_direction!r}, got {link_direction!r}"
            )
        record_kind = metadata.get("record_kind")
        if record_kind is not None and record_kind not in schema.RECORD_KINDS:
            raise DatasetFormatError(
                f"{metadata_path} has invalid record_kind: {record_kind!r}"
            )
        if role == schema.ROLE_UE_SYNC_SEARCH_RX:
            if record_kind != schema.RECORD_KIND_SYNC_SEARCH_BATCH:
                raise DatasetFormatError(
                    f"{metadata_path} pre-sync role requires sync_search_batch record_kind"
                )
            stream = metadata.get("stream")
            sync_search = metadata.get("sync_search")
            if not isinstance(stream, dict) or not isinstance(sync_search, dict):
                raise DatasetFormatError(
                    f"{metadata_path} pre-sync role requires stream and sync_search metadata"
                )
            stream_integer_fields = (
                "source_stream_index",
                "requested_sample_count",
                "transferred_sample_count",
                "call_count",
                "metadata_entries_dropped",
            )
            for field_name in stream_integer_fields:
                value = stream.get(field_name)
                if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                    raise DatasetFormatError(
                        f"{metadata_path} stream.{field_name} must be a non-negative integer"
                    )
            if stream.get("state") != "SYNC_SEARCH":
                raise DatasetFormatError(
                    f"{metadata_path} pre-sync stream.state must be 'SYNC_SEARCH'"
                )
            if stream["transferred_sample_count"] > stream["requested_sample_count"]:
                raise DatasetFormatError(
                    f"{metadata_path} stream transferred samples exceed requested samples"
                )
            if not isinstance(stream.get("complete"), bool) or not isinstance(
                stream.get("stale_generation"), bool
            ):
                raise DatasetFormatError(
                    f"{metadata_path} stream complete/stale_generation must be booleans"
                )
            chunks = stream.get("chunks")
            if not isinstance(chunks, list) or not all(isinstance(chunk, dict) for chunk in chunks):
                raise DatasetFormatError(f"{metadata_path} stream.chunks must be an object array")
            chunk_integer_fields = (
                "destination_sample_offset",
                "requested_sample_count",
                "transferred_sample_count",
                "radio_time_ns",
                "host_time_ns",
                "fragment_offset",
            )
            chunk_boolean_fields = (
                "has_time_spec",
                "start_of_burst",
                "end_of_burst",
                "more_fragments",
                "out_of_sequence",
            )
            for chunk in chunks:
                if any(
                    not isinstance(chunk.get(field_name), int)
                    or isinstance(chunk.get(field_name), bool)
                    for field_name in chunk_integer_fields
                ):
                    raise DatasetFormatError(
                        f"{metadata_path} stream chunk integer fields are invalid"
                    )
                if any(not isinstance(chunk.get(field_name), bool) for field_name in chunk_boolean_fields):
                    raise DatasetFormatError(
                        f"{metadata_path} stream chunk state fields must be booleans"
                    )
                if not isinstance(chunk.get("error_code"), str):
                    raise DatasetFormatError(
                        f"{metadata_path} stream chunk error_code must be a string"
                    )
                if chunk["destination_sample_offset"] < 0 or chunk[
                    "requested_sample_count"
                ] < 0 or chunk["transferred_sample_count"] < 0:
                    raise DatasetFormatError(
                        f"{metadata_path} stream chunk sample fields must be non-negative"
                    )
                if chunk["transferred_sample_count"] > chunk["requested_sample_count"]:
                    raise DatasetFormatError(
                        f"{metadata_path} stream chunk transferred samples exceed requested samples"
                    )
            if stream["call_count"] != len(chunks) + stream["metadata_entries_dropped"]:
                raise DatasetFormatError(
                    f"{metadata_path} stream.call_count does not match chunks plus dropped metadata"
                )
            if stream["metadata_entries_dropped"] == 0:
                transferred_sum = sum(
                    chunk.get("transferred_sample_count", -1) for chunk in chunks
                )
                if transferred_sum != stream["transferred_sample_count"]:
                    raise DatasetFormatError(
                        f"{metadata_path} stream chunk sample total mismatch"
                    )
            if stream["complete"] != (
                stream["transferred_sample_count"] == stream["requested_sample_count"]
            ):
                raise DatasetFormatError(
                    f"{metadata_path} stream.complete conflicts with sample counts"
                )
            artifacts = metadata.get("artifacts", {})
            raw_info = artifacts.get("rx_raw_iq") if isinstance(artifacts, dict) else None
            if stream["transferred_sample_count"] > 0:
                if not isinstance(raw_info, dict) or raw_info.get("sample_count") != stream[
                    "transferred_sample_count"
                ]:
                    raise DatasetFormatError(
                        f"{metadata_path} pre-sync raw IQ count must equal transferred samples"
                    )
            sync_boolean_fields = (
                "evaluated",
                "sync_found",
                "secondary_sync_enabled",
                "secondary_sync_used",
                "cfo_training_enabled",
                "cfo_valid",
                "alignment_scheduled",
            )
            if any(not isinstance(sync_search.get(field_name), bool) for field_name in sync_boolean_fields):
                raise DatasetFormatError(
                    f"{metadata_path} sync_search state fields must be booleans"
                )
            if sync_search["sync_found"] and not sync_search["evaluated"]:
                raise DatasetFormatError(
                    f"{metadata_path} sync_found requires evaluated=true"
                )
            if sync_search["secondary_sync_used"] and not sync_search[
                "secondary_sync_enabled"
            ]:
                raise DatasetFormatError(
                    f"{metadata_path} secondary_sync_used requires secondary_sync_enabled"
                )
            if not isinstance(sync_search.get("zc_root"), int) or isinstance(
                sync_search.get("zc_root"), bool
            ):
                raise DatasetFormatError(f"{metadata_path} sync_search.zc_root must be an integer")
            period = sync_search.get("cfo_training_period_samples")
            if not isinstance(period, int) or isinstance(period, bool) or period < 0:
                raise DatasetFormatError(
                    f"{metadata_path} sync_search.cfo_training_period_samples must be non-negative"
                )
            if sync_search["cfo_training_enabled"] and period == 0:
                raise DatasetFormatError(
                    f"{metadata_path} enabled CFO training requires a positive period"
                )
            for field_name in (
                "zc_position_samples",
                "available_symbols",
                "alignment_samples",
            ):
                if not isinstance(sync_search.get(field_name), int) or isinstance(
                    sync_search.get(field_name), bool
                ):
                    raise DatasetFormatError(
                        f"{metadata_path} sync_search.{field_name} must be an integer"
                    )
            for field_name in (
                "zc_peak_power",
                "zc_average_power",
                "zc_peak_to_average",
                "zc_peak_to_average_db",
                "zc_threshold_ratio",
                "secondary_sync_metric",
                "cfo_training_metric",
                "cfo_hz",
            ):
                value = sync_search.get(field_name)
                if (
                    not isinstance(value, (int, float))
                    or isinstance(value, bool)
                    or not math.isfinite(float(value))
                ):
                    raise DatasetFormatError(
                        f"{metadata_path} sync_search.{field_name} must be finite numeric"
                    )
        is_sensing_role = (
            schema.is_monostatic_role(role) or role == schema.ROLE_UE_BISTATIC
        )
        if is_sensing_role:
            if record_kind not in {
                schema.RECORD_KIND_PAIRED_RADIO_FRAME,
                schema.RECORD_KIND_SENSING_BATCH,
            }:
                raise DatasetFormatError(
                    f"{metadata_path} sensing role requires paired or batch record_kind"
                )
            sensing = metadata.get("sensing")
            if not isinstance(sensing, dict):
                raise DatasetFormatError(
                    f"{metadata_path} sensing role requires sensing metadata"
                )
            reference_bin = sensing.get("range_reference_bin")
            range_fft_size = sensing.get("range_fft_size")
            if reference_bin is not None and (
                not isinstance(reference_bin, int)
                or reference_bin < 0
                or not isinstance(range_fft_size, int)
                or reference_bin >= range_fft_size
            ):
                raise DatasetFormatError(
                    f"{metadata_path} sensing.range_reference_bin must be within range_fft_size"
                )
            range_reference = sensing.get("range_reference")
            if range_reference is not None and (
                not isinstance(range_reference, str) or not range_reference
            ):
                raise DatasetFormatError(
                    f"{metadata_path} sensing.range_reference must be a non-empty string"
                )
        if role in {schema.ROLE_UE_UPLINK_TX, schema.ROLE_BS_UPLINK_RX}:
            duplex_period = metadata.get("duplex_period")
            if not isinstance(duplex_period, dict):
                raise DatasetFormatError(
                    f"{metadata_path} uplink role requires duplex_period metadata"
                )
            offset = duplex_period.get("active_window_offset_samples")
            count = duplex_period.get("active_window_sample_count")
            if not isinstance(offset, int) or offset < 0:
                raise DatasetFormatError(
                    f"{metadata_path} active_window_offset_samples must be a non-negative int"
                )
            if not isinstance(count, int) or count <= 0:
                raise DatasetFormatError(
                    f"{metadata_path} active_window_sample_count must be a positive int"
                )
            for key in ("timing_advance_samples", "rx_alignment_shift_samples"):
                value = duplex_period.get(key)
                if value is not None and not isinstance(value, int):
                    raise DatasetFormatError(
                        f"{metadata_path} duplex_period.{key} must be int or null"
                    )
            waveform_enabled = duplex_period.get("waveform_enabled")
            if waveform_enabled is not None and not isinstance(waveform_enabled, bool):
                raise DatasetFormatError(
                    f"{metadata_path} duplex_period.waveform_enabled must be bool or null"
                )
            if role == schema.ROLE_UE_UPLINK_TX:
                if waveform_enabled is not True:
                    raise DatasetFormatError(
                        f"{metadata_path} committed UL TX requires waveform_enabled=true"
                    )
                idle_waveform = duplex_period.get("idle_waveform")
                if not isinstance(idle_waveform, str) or not idle_waveform:
                    raise DatasetFormatError(
                        f"{metadata_path} UL TX requires non-empty idle_waveform"
                    )
        if metadata.get("local_capture_index") != entry.get("local_capture_index"):
            raise DatasetFormatError(
                f"{metadata_path} local_capture_index mismatch: "
                f"{metadata.get('local_capture_index')!r} != {entry.get('local_capture_index')!r}"
            )

        identity = metadata.get("identity")
        if not isinstance(identity, dict):
            raise DatasetFormatError(f"{metadata_path} identity must be an object")
        for key in _IDENTITY_REQUIRED_KEYS:
            if key not in identity:
                raise DatasetFormatError(f"{metadata_path} identity missing required key: {key}")
            value = identity[key]
            if value == "":
                raise DatasetFormatError(f"{metadata_path} identity key '{key}' cannot be empty string")
            if value is not None and not isinstance(value, int):
                raise DatasetFormatError(f"{metadata_path} identity key '{key}' must be int or null")

        self._validate_power_control_metadata(metadata, metadata_path)

        provenance = metadata.get("provenance")
        if isinstance(provenance, dict):
            rx_grid_stage = provenance.get("rx_grid_stage")
            if "rx_symbol_grid" in metadata.get("artifacts", {}) and rx_grid_stage != "post_fft_pre_equalizer":
                raise DatasetFormatError(
                    f"{metadata_path} provenance.rx_grid_stage must be 'post_fft_pre_equalizer' when rx_symbol_grid exists"
                )

        rx_packets = metadata.get("rx_packets")
        if rx_packets is not None:
            if not isinstance(rx_packets, list):
                raise DatasetFormatError(f"{metadata_path} rx_packets must be an array")
            artifacts = metadata.get("artifacts", {})
            decoded_info = artifacts.get("decoded_payload") if isinstance(artifacts, dict) else None
            decoded_size = None
            if isinstance(decoded_info, dict):
                shape = decoded_info.get("shape")
                if isinstance(shape, list) and len(shape) == 1 and isinstance(shape[0], int):
                    decoded_size = shape[0]
            if rx_packets and decoded_size is None:
                raise DatasetFormatError(
                    f"{metadata_path} non-empty rx_packets requires decoded_payload artifact"
                )
            for packet_index, packet in enumerate(rx_packets):
                if not isinstance(packet, dict):
                    raise DatasetFormatError(
                        f"{metadata_path} rx_packets[{packet_index}] must be an object"
                    )
                sequence = packet.get("packet_sequence")
                flags = packet.get("flags")
                offset = packet.get("payload_offset")
                size = packet.get("payload_size")
                if not isinstance(sequence, int) or not 0 <= sequence <= 0xFFFF:
                    raise DatasetFormatError(
                        f"{metadata_path} rx_packets[{packet_index}].packet_sequence must be uint16"
                    )
                if not isinstance(flags, int) or not 0 <= flags <= 0xFF:
                    raise DatasetFormatError(
                        f"{metadata_path} rx_packets[{packet_index}].flags must be uint8"
                    )
                if (
                    not isinstance(offset, int)
                    or not isinstance(size, int)
                    or offset < 0
                    or size < 0
                    or decoded_size is None
                    or offset + size > decoded_size
                ):
                    raise DatasetFormatError(
                        f"{metadata_path} rx_packets[{packet_index}] payload range is invalid"
                    )

    def _validate_power_control_metadata(
        self,
        metadata: Dict[str, Any],
        metadata_path: Path,
    ) -> None:
        candidate = metadata.get("power_control_candidate")
        if candidate is not None:
            if not isinstance(candidate, dict):
                raise DatasetFormatError(
                    f"{metadata_path} power_control_candidate must be an object"
                )
            if candidate.get("phase_contract") != schema.POWER_CONTROL_CONTRACT_PHASE3:
                raise DatasetFormatError(
                    f"{metadata_path} has unsupported power_control_candidate phase_contract"
                )
            if candidate.get("status") not in schema.POWER_CONTROL_PHASE3_CANDIDATE_STATUSES:
                raise DatasetFormatError(
                    f"{metadata_path} power_control_candidate status is invalid"
                )
            candidate_source = candidate.get("source")
            if candidate_source not in schema.POWER_CONTROL_PHASE3_CSI_SOURCES:
                raise DatasetFormatError(
                    f"{metadata_path} power_control_candidate source is invalid"
                )
            if candidate_source in {schema.POWER_CONTROL_PHASE3_DOWNLINK_CSI_SOURCE,
                                    schema.POWER_CONTROL_PHASE3_DOWNLINK_JOINT_CSI_SOURCE}:
                if candidate.get("communication_csi_source") != "downlink_feedback" or candidate.get("communication_ber_enforced") is not True:
                    raise DatasetFormatError(f"{metadata_path} downlink CSI source/BER provenance mismatch")
                for key in ("communication_measurement_frame", "communication_measured_plan_id", "communication_feedback_token"):
                    value = candidate.get(key)
                    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                        raise DatasetFormatError(f"{metadata_path} invalid downlink CSI {key}")
                if candidate["communication_feedback_token"] == 0:
                    raise DatasetFormatError(f"{metadata_path} missing downlink CSI token")
                for key in ("communication_measurement_noise", "communication_candidate_scale_floor",
                            "communication_rx_gain_db", "communication_tx_gain_db"):
                    value = candidate.get(key)
                    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                        raise DatasetFormatError(f"{metadata_path} invalid downlink CSI {key}")
                if candidate["communication_measurement_noise"] <= 0 or candidate["communication_candidate_scale_floor"] <= 0:
                    raise DatasetFormatError(f"{metadata_path} invalid downlink CSI noise/scale")
            for key in ("source_air_frame", "csi_observations"):
                value = candidate.get(key)
                if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                    raise DatasetFormatError(
                        f"{metadata_path} power_control_candidate.{key} must be a non-negative integer"
                    )
            for key in (
                "csi_raw_mean_gain",
                "csi_normalized_mean_gain",
                "matched_filter_metric",
                "reciprocal_filter_metric",
            ):
                value = candidate.get(key)
                if (
                    not isinstance(value, (int, float))
                    or isinstance(value, bool)
                    or not math.isfinite(float(value))
                    or float(value) < 0.0
                ):
                    raise DatasetFormatError(
                        f"{metadata_path} power_control_candidate.{key} must be finite and non-negative"
                    )
            if candidate.get("csi_observations", 0) <= 0:
                raise DatasetFormatError(
                    f"{metadata_path} power_control_candidate.csi_observations must be positive"
                )
            if candidate_source in {
                schema.POWER_CONTROL_PHASE3_JOINT_CSI_SOURCE,
                schema.POWER_CONTROL_PHASE3_DOWNLINK_JOINT_CSI_SOURCE,
                schema.POWER_CONTROL_PHASE3_STANDALONE_CSI_SOURCE,
                schema.POWER_CONTROL_PHASE3_ANNOUNCEMENT_CSI_SOURCE,
            }:
                for key in (
                    "monostatic_source_air_frame",
                    "monostatic_csi_observations",
                ):
                    value = candidate.get(key)
                    if (
                        not isinstance(value, int)
                        or isinstance(value, bool)
                        or value < 0
                    ):
                        raise DatasetFormatError(
                            f"{metadata_path} power_control_candidate.{key} "
                            "must be a non-negative integer"
                        )
                if candidate.get("monostatic_csi_observations", 0) <= 0:
                    raise DatasetFormatError(
                        f"{metadata_path} power_control_candidate."
                        "monostatic_csi_observations must be positive"
                    )
                for key in (
                    "monostatic_csi_raw_mean_gain",
                    "monostatic_csi_raw_minimum_gain",
                    "monostatic_csi_raw_maximum_gain",
                    "monostatic_csi_normalized_mean_gain",
                    "channel_weighted_sensing_metric",
                ):
                    value = candidate.get(key)
                    if (
                        not isinstance(value, (int, float))
                        or isinstance(value, bool)
                        or not math.isfinite(float(value))
                        or float(value) < 0.0
                    ):
                        raise DatasetFormatError(
                            f"{metadata_path} power_control_candidate.{key} "
                            "must be finite and non-negative"
                        )
                artifacts = metadata.get("artifacts", {})
                required_artifacts = ["power_control_monostatic_csi"]
                if candidate_source in {schema.POWER_CONTROL_PHASE3_JOINT_CSI_SOURCE,
                                        schema.POWER_CONTROL_PHASE3_DOWNLINK_JOINT_CSI_SOURCE}:
                    age = candidate.get("joint_csi_age_frames")
                    if (
                        not isinstance(age, int)
                        or isinstance(age, bool)
                        or age < 0
                    ):
                        raise DatasetFormatError(
                            f"{metadata_path} power_control_candidate."
                            "joint_csi_age_frames must be a non-negative integer"
                        )
                    required_artifacts.append("power_control_communication_csi")
                for key in required_artifacts:
                    if key not in artifacts:
                        raise DatasetFormatError(
                            f"{metadata_path} monostatic CSI candidate is missing "
                            f"artifact {key}"
                        )

            # Reuse the Phase 0 AllocationPlan validation for the common plan
            # fields while preventing recursive candidate validation.
            candidate_metadata = dict(metadata)
            candidate_metadata.pop("power_control_candidate", None)
            candidate_metadata["power_control"] = candidate
            self._validate_power_control_metadata(candidate_metadata, metadata_path)

        plan = metadata.get("power_control")
        if plan is None:
            return
        if not isinstance(plan, dict):
            raise DatasetFormatError(f"{metadata_path} power_control must be an object")
        if plan.get("contract") != schema.POWER_CONTROL_CONTRACT_PHASE0:
            raise DatasetFormatError(f"{metadata_path} has unsupported power_control contract")
        if plan.get("wire_version") != schema.POWER_CONTROL_WIRE_VERSION:
            raise DatasetFormatError(f"{metadata_path} has unsupported power_control wire_version")

        for key in ("plan_id", "activation_frame"):
            value = plan.get(key)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise DatasetFormatError(
                    f"{metadata_path} power_control.{key} must be a non-negative integer"
                )
        if plan.get("sensing_mode") not in schema.POWER_CONTROL_SENSING_MODES:
            raise DatasetFormatError(
                f"{metadata_path} power_control.sensing_mode must be MF or RF"
            )
        coherent_symbols = plan.get("coherent_symbols")
        if (
            not isinstance(coherent_symbols, int)
            or isinstance(coherent_symbols, bool)
            or coherent_symbols <= 0
        ):
            raise DatasetFormatError(
                f"{metadata_path} power_control.coherent_symbols must be positive"
            )
        if plan.get("allocation_axis") != schema.POWER_CONTROL_ALLOCATION_AXIS:
            raise DatasetFormatError(
                f"{metadata_path} power_control.allocation_axis is invalid"
            )

        constraints = plan.get("constraints")
        if not isinstance(constraints, dict):
            raise DatasetFormatError(
                f"{metadata_path} power_control.constraints must be an object"
            )

        def finite_number(key: str) -> float:
            value = constraints.get(key)
            if (
                not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not math.isfinite(float(value))
            ):
                raise DatasetFormatError(
                    f"{metadata_path} power_control.constraints.{key} must be finite"
                )
            return float(value)

        average_power = finite_number("average_power")
        peak_power = finite_number("peak_power")
        minimum_rate = finite_number("minimum_average_rate")
        ber_threshold = finite_number("ber_threshold")
        if average_power <= 0.0 or peak_power <= 0.0 or peak_power < average_power:
            raise DatasetFormatError(
                f"{metadata_path} power_control power constraints are invalid"
            )
        if minimum_rate < 0.0:
            raise DatasetFormatError(
                f"{metadata_path} power_control minimum_average_rate is invalid"
            )
        if not 0.0 < ber_threshold < 0.5:
            raise DatasetFormatError(
                f"{metadata_path} power_control ber_threshold is invalid"
            )

        ofdm = metadata.get("ofdm")
        fft_size = ofdm.get("fft_size") if isinstance(ofdm, dict) else None
        if not isinstance(fft_size, int) or isinstance(fft_size, bool) or fft_size <= 0:
            raise DatasetFormatError(
                f"{metadata_path} power_control requires a positive OFDM fft_size"
            )
        arrays = {
            "constellation_ids": plan.get("constellation_ids"),
            "constellation_names": plan.get("constellation_names"),
            "bits_per_symbol": plan.get("bits_per_symbol"),
            "power_linear": plan.get("power_linear"),
        }
        for key, values in arrays.items():
            if not isinstance(values, list) or len(values) != fft_size:
                raise DatasetFormatError(
                    f"{metadata_path} power_control.{key} length must equal OFDM fft_size"
                )

        constellation_ids = arrays["constellation_ids"]
        constellation_names = arrays["constellation_names"]
        bits_per_symbol = arrays["bits_per_symbol"]
        power_linear = arrays["power_linear"]
        total_rate = 0.0
        total_power = 0.0
        for index, constellation_id in enumerate(constellation_ids):
            if (
                not isinstance(constellation_id, int)
                or isinstance(constellation_id, bool)
                or constellation_id not in schema.CONSTELLATION_IDS
            ):
                raise DatasetFormatError(
                    f"{metadata_path} power_control.constellation_ids[{index}] is unknown"
                )
            if constellation_names[index] != schema.CONSTELLATION_NAMES[constellation_id]:
                raise DatasetFormatError(
                    f"{metadata_path} power_control constellation name mismatch at {index}"
                )
            expected_bits = schema.CONSTELLATION_BITS_PER_SYMBOL[constellation_id]
            if bits_per_symbol[index] != expected_bits:
                raise DatasetFormatError(
                    f"{metadata_path} power_control bit width mismatch at {index}"
                )
            power = power_linear[index]
            if (
                not isinstance(power, (int, float))
                or isinstance(power, bool)
                or not math.isfinite(float(power))
                or float(power) <= 0.0
                or float(power) > peak_power + 1.0e-9
            ):
                raise DatasetFormatError(
                    f"{metadata_path} power_control.power_linear[{index}] is invalid"
                )
            total_rate += expected_bits
            total_power += float(power)

        measured_power = total_power / fft_size
        if not math.isclose(measured_power, average_power, rel_tol=1.0e-9, abs_tol=1.0e-9):
            raise DatasetFormatError(
                f"{metadata_path} power_control average_power does not match allocation"
            )
        if total_rate / fft_size + 1.0e-9 < minimum_rate:
            raise DatasetFormatError(
                f"{metadata_path} power_control allocation violates minimum_average_rate"
            )

    def _validate_artifacts(self, frame_dir: Path, metadata: Dict[str, Any]) -> None:
        artifacts = metadata.get("artifacts")
        if artifacts is None:
            return
        if not isinstance(artifacts, dict):
            raise ArtifactValidationError(f"{frame_dir} metadata artifacts must be an object")

        ofdm = metadata.get("ofdm", {})
        fft_size = ofdm.get("fft_size")
        num_symbols = ofdm.get("num_symbols")

        for artifact_name, info in artifacts.items():
            if not isinstance(info, dict):
                raise ArtifactValidationError(f"{frame_dir} artifact '{artifact_name}' metadata must be an object")
            artifact_path = _safe_resolve_relative(
                info.get("path"),
                base=frame_dir,
                dataset_root=self.root,
                label=f"artifact path {artifact_name}",
            )
            if not _is_within(artifact_path, frame_dir.resolve()):
                raise ArtifactValidationError(
                    f"Artifact '{artifact_name}' path must stay inside frame directory: {info.get('path')}"
                )
            if self.storage and not self.storage.contains(artifact_path):
                raise ArtifactValidationError(f"Artifact absent from storage inventory: {artifact_name}")
            if not artifact_path.exists() and not (self.storage and self.storage.contains(artifact_path)):
                raise MissingArtifactError(f"Artifact '{artifact_name}' declared but missing: {artifact_path}")

            dtype = info.get("dtype")
            raw = self.storage.read_bytes(artifact_path) if self.storage else None
            if str(info.get("path", "")).endswith(".npy"):
                arr = (np.load(io.BytesIO(raw), allow_pickle=False) if raw is not None
                       else np.load(artifact_path, mmap_mode="r", allow_pickle=False))
                if isinstance(dtype, str) and dtype != arr.dtype.str:
                    raise ArtifactValidationError(
                        f"Artifact '{artifact_name}' dtype mismatch: metadata={dtype}, actual={arr.dtype.str}"
                    )
                expected_shape = info.get("shape")
                if expected_shape is not None:
                    expected_shape_tuple = _parse_shape(expected_shape, artifact_name)
                    if tuple(arr.shape) != expected_shape_tuple:
                        raise ArtifactValidationError(
                            f"Artifact '{artifact_name}' shape mismatch: metadata={expected_shape_tuple}, actual={tuple(arr.shape)}"
                        )
                axes = info.get("axes")
                if artifact_name in {"tx_symbol_grid", "rx_symbol_grid", "rx_equalized_grid"}:
                    if tuple(arr.shape) != (fft_size, num_symbols):
                        raise ArtifactValidationError(
                            f"Artifact '{artifact_name}' shape must match (fft_size, num_symbols)"
                        )
                    if axes is not None and tuple(axes) != tuple(schema.GRID_AXIS_ORDER):
                        raise ArtifactValidationError(
                            f"Artifact '{artifact_name}' axes mismatch: expected {schema.GRID_AXIS_ORDER}, got {axes}"
                        )
                if artifact_name == "channel_est":
                    if not isinstance(axes, list):
                        raise ArtifactValidationError("Artifact 'channel_est' must declare axes")
                    if "subcarrier" not in axes:
                        raise ArtifactValidationError("Artifact 'channel_est' axes must include 'subcarrier'")
                    subcarrier_axis = axes.index("subcarrier")
                    if arr.shape[subcarrier_axis] != fft_size:
                        raise ArtifactValidationError("Artifact 'channel_est' subcarrier axis size must equal fft_size")
                if artifact_name in {
                    "sensing_channel_pre_mti",
                    "sensing_channel_post_mti",
                }:
                    sensing = metadata.get("sensing")
                    if not isinstance(sensing, dict):
                        raise ArtifactValidationError(
                            f"Artifact '{artifact_name}' requires sensing metadata"
                        )
                    symbol_count = sensing.get("symbol_count")
                    range_fft_size = sensing.get("range_fft_size")
                    if (
                        not isinstance(symbol_count, int)
                        or symbol_count <= 0
                        or not isinstance(range_fft_size, int)
                        or range_fft_size <= 0
                    ):
                        raise ArtifactValidationError(
                            "Sensing dimensions must be positive integers"
                        )
                    if tuple(arr.shape) != (symbol_count, range_fft_size):
                        raise ArtifactValidationError(
                            f"Artifact '{artifact_name}' shape must match "
                            "(sensing.symbol_count, sensing.range_fft_size)"
                        )
                    if axes is not None and tuple(axes) != tuple(
                        schema.SENSING_CHANNEL_AXIS_ORDER
                    ):
                        raise ArtifactValidationError(
                            f"Artifact '{artifact_name}' axes mismatch"
                        )
                    selected_symbols = sensing.get("selected_symbol_indices")
                    selected_subcarriers = sensing.get(
                        "selected_subcarrier_indices"
                    )
                    if (
                        not isinstance(selected_symbols, list)
                        or len(selected_symbols) != symbol_count
                        or not all(isinstance(value, int) for value in selected_symbols)
                    ):
                        raise ArtifactValidationError(
                            "sensing.selected_symbol_indices must contain one "
                            "integer per slow-time row"
                        )
                    if (
                        not isinstance(selected_subcarriers, list)
                        or not selected_subcarriers
                        or len(selected_subcarriers) > range_fft_size
                        or not all(
                            isinstance(value, int) for value in selected_subcarriers
                        )
                    ):
                        raise ArtifactValidationError(
                            "sensing.selected_subcarrier_indices must be a "
                            "non-empty integer list no longer than range_fft_size"
                        )
                    calibration = sensing.get("calibration")
                    if (
                        isinstance(calibration, dict)
                        and calibration.get("applied") is True
                    ):
                        digest = calibration.get("sha256")
                        if (
                            not isinstance(digest, str)
                            or re.fullmatch(r"[0-9a-f]{64}", digest) is None
                        ):
                            raise ArtifactValidationError(
                                "Applied sensing calibration requires a SHA-256 digest"
                            )
                if artifact_name == "rd_complex":
                    sensing = metadata.get("sensing")
                    if not isinstance(sensing, dict):
                        raise ArtifactValidationError(
                            "Artifact 'rd_complex' requires sensing metadata"
                        )
                    expected = (
                        sensing.get("doppler_fft_size"),
                        sensing.get("range_fft_size"),
                    )
                    if tuple(arr.shape) != expected:
                        raise ArtifactValidationError(
                            "Artifact 'rd_complex' shape must match "
                            "(sensing.doppler_fft_size, sensing.range_fft_size)"
                        )
                    if axes is not None and tuple(axes) != ("doppler_bin", "range_bin"):
                        raise ArtifactValidationError(
                            "Artifact 'rd_complex' axes must be "
                            "('doppler_bin', 'range_bin')"
                        )
            else:
                if artifact_name in _BIT_ARTIFACT_KEYS:
                    with (io.BytesIO(raw) if raw is not None else artifact_path.open("rb")) as bit_file:
                        while True:
                            chunk = bit_file.read(_BIT_VALIDATION_CHUNK_BYTES)
                            if not chunk:
                                break
                            bit_values = np.frombuffer(chunk, dtype=np.uint8)
                            if np.logical_and(bit_values != 0, bit_values != 1).any():
                                raise ArtifactValidationError(
                                    f"Artifact '{artifact_name}' must contain only 0/1 bits"
                                )
                if dtype == "<f4-iq-interleaved":
                    sample_count = info.get("sample_count")
                    if not isinstance(sample_count, int) or sample_count < 0:
                        raise ArtifactValidationError(
                            f"Artifact '{artifact_name}' must declare non-negative integer sample_count"
                        )
                    expected_size = sample_count * 2 * np.dtype(schema.FLOAT32_LE).itemsize
                    actual_size = len(raw) if raw is not None else artifact_path.stat().st_size
                    if expected_size != actual_size:
                        raise ArtifactValidationError(
                            f"Artifact '{artifact_name}' size mismatch: expected {expected_size}, actual {actual_size}"
                        )
                elif isinstance(dtype, str) and info.get("shape") is not None:
                    shape = _parse_shape(info["shape"], artifact_name)
                    expected_size = math.prod(shape) * np.dtype(dtype).itemsize
                    actual_size = len(raw) if raw is not None else artifact_path.stat().st_size
                    if actual_size != expected_size:
                        raise ArtifactValidationError(
                            f"Artifact '{artifact_name}' size mismatch: expected {expected_size}, actual {actual_size}"
                        )

        self._validate_config_hashes(frame_dir=frame_dir, metadata=metadata)

    def _validate_config_hashes(self, frame_dir: Path, metadata: Dict[str, Any]) -> None:
        configs = metadata.get("configs")
        if not isinstance(configs, dict):
            raise ArtifactValidationError(f"{frame_dir} metadata configs must be an object")
        for cfg_name in (schema.ARTIFACT_CONFIG_BS_YAML, schema.ARTIFACT_CONFIG_UE_YAML):
            cfg_info = configs.get(cfg_name)
            if not isinstance(cfg_info, dict):
                raise ArtifactValidationError(f"{frame_dir} configs missing entry for {cfg_name}")
            path_value = cfg_info.get("path")
            sha_expected = cfg_info.get("sha256")
            if path_value is None and sha_expected is None:
                continue
            cfg_path = _safe_resolve_relative(
                path_value,
                base=frame_dir,
                dataset_root=self.root,
                label=f"config path {cfg_name}",
            )
            session_configs = (self.root / "configs").resolve()
            legacy_frame_configs = (frame_dir / "config").resolve()
            if not (
                _is_within(cfg_path, session_configs)
                or _is_within(cfg_path, legacy_frame_configs)
            ):
                raise ArtifactValidationError(
                    f"Config '{cfg_name}' path must stay in Dataset configs/ "
                    f"or the legacy frame config/ directory: {path_value}"
                )
            if not cfg_path.exists():
                raise MissingArtifactError(f"Config snapshot missing: {cfg_path}")
            if not isinstance(sha_expected, str) or not sha_expected:
                raise ArtifactValidationError(f"{frame_dir} config '{cfg_name}' sha256 must be non-empty string")
            digest = hashlib.sha256(cfg_path.read_bytes()).hexdigest()
            if digest != sha_expected:
                raise ArtifactValidationError(
                    f"{frame_dir} config '{cfg_name}' sha256 mismatch: expected {sha_expected}, got {digest}"
                )

    def _raise_from_report(self) -> DatasetFormatError:
        if not self._report.errors:
            return DatasetFormatError("Dataset validation failed with unknown error")
        first = self._report.errors[0]
        if first.code == "duplicate_frame_identity":
            return DuplicateFrameError(first.message)
        if first.code == "schema_version":
            return SchemaVersionError(first.message)
        if first.code == "artifact_validation":
            return ArtifactValidationError(first.message)
        return DatasetFormatError(first.message)


def _parse_shape(value: Any, artifact_name: str) -> tuple[int, ...]:
    if not isinstance(value, list) or not all(isinstance(x, int) for x in value):
        raise ArtifactValidationError(f"Artifact '{artifact_name}' shape must be an integer list")
    return tuple(value)


def _parse_version(version: str) -> tuple[int, int]:
    m = re.fullmatch(r"([0-9]+)\.([0-9]+)", version)
    if m is None:
        raise ValueError(f"invalid version string: {version!r}")
    return int(m.group(1)), int(m.group(2))


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _safe_resolve_relative(path_value: Any, base: Path, dataset_root: Path, label: str) -> Path:
    if not isinstance(path_value, str) or not path_value:
        raise DatasetFormatError(f"{label} must be a non-empty relative path")
    rel = Path(path_value)
    if rel.is_absolute():
        raise DatasetFormatError(f"{label} must be relative: {path_value}")
    resolved = (base / rel).resolve()
    dataset_root_resolved = dataset_root.resolve()
    if not _is_within(resolved, dataset_root_resolved):
        raise DatasetFormatError(f"{label} escapes dataset root: {path_value}")
    return resolved


def _load_json_object(path: Path, label: str) -> Dict[str, Any]:
    try:
        obj = json.loads(path.read_text(encoding=schema.JSON_ENCODING))
    except json.JSONDecodeError as exc:
        raise DatasetFormatError(f"{label} is not valid JSON ({path}): {exc}") from exc
    if not isinstance(obj, dict):
        raise DatasetFormatError(f"{label} must be a JSON object ({path})")
    return obj
