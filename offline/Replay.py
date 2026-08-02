"""Deterministic IQ/grid replay for OpenISAC Offline Dataset v1.

Replay deliberately starts at the receiver's recorded frame boundary.  IQ mode
repeats CP removal and the normalized OFDM FFT; grid mode starts from the saved
post-FFT/pre-equalizer grid.  Both modes feed the same receiver-DSP adapter so
tests can distinguish input/reconstruction regressions from later DSP changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Iterator, Mapping, Optional, Protocol, runtime_checkable

import numpy as np

from . import schema
from .DatasetLoader import DatasetLoader, OfflineDatasetError, OfflineFrame


class ReplayError(OfflineDatasetError):
    """Raised when a dataset frame cannot be replayed without guessing."""


class ReplayMode(str, Enum):
    IQ = "iq"
    GRID = "grid"


_RECEIVER_ROLES = frozenset(
    {
        schema.ROLE_UE_DOWNLINK_RX,
        schema.ROLE_BS_UPLINK_RX,
    }
)


@dataclass(frozen=True)
class ReplayedFrame:
    """One receiver frame normalized to a pre-equalizer grid."""

    source: OfflineFrame
    mode: ReplayMode
    grid: np.ndarray
    active_window_offset_samples: int
    active_window_sample_count: int

    @property
    def identity(self) -> dict[str, Any]:
        return self.source.identity

    @property
    def local_capture_index(self) -> int:
        return int(self.source.index_entry["local_capture_index"])


@dataclass(frozen=True)
class ReceiverDSPResult:
    """Reference receiver-DSP output used by regression adapters."""

    equalized_grid: np.ndarray
    llr: np.ndarray
    channel_grid: np.ndarray


@runtime_checkable
class ReceiverDSPAdapter(Protocol):
    """Adapter boundary for a receiver implementation under replay."""

    @property
    def name(self) -> str:
        ...

    def process(self, frame: ReplayedFrame) -> ReceiverDSPResult:
        ...


class ReferenceQpskReceiverDSPAdapter:
    """Portable LS-channel equalizer and diagnostic QPSK soft demapper.

    This adapter is intentionally decoder-independent.  It supplies a stable
    Phase-4 regression boundary; a future production receiver can implement the
    same protocol without changing ReplaySource or the replay CLI.
    """

    def __init__(self, noise_variance: float = 1.0, channel_epsilon: float = 1.0e-8):
        if not np.isfinite(noise_variance) or noise_variance <= 0:
            raise ValueError("noise_variance must be finite and positive")
        if not np.isfinite(channel_epsilon) or channel_epsilon <= 0:
            raise ValueError("channel_epsilon must be finite and positive")
        self._noise_variance = float(noise_variance)
        self._channel_epsilon = float(channel_epsilon)

    @property
    def name(self) -> str:
        return "reference_qpsk_ls"

    def process(self, frame: ReplayedFrame) -> ReceiverDSPResult:
        channel = frame.source.load_npy("channel_est", required=True)
        if channel is None:  # required=True already raises; keeps type-checkers precise.
            raise ReplayError(f"{frame.source.path}: missing channel_est")
        anchors = frame.source.load_npy("channel_anchor_symbols", required=False)
        channel_grid = _expand_channel(
            np.asarray(channel),
            None if anchors is None else np.asarray(anchors),
            frame.grid.shape,
            frame.source.path,
        )

        equalized = np.zeros(frame.grid.shape, dtype=np.complex64)
        valid = np.abs(channel_grid) > self._channel_epsilon
        np.divide(frame.grid, channel_grid, out=equalized, where=valid)
        scale = np.float32(2.0 / self._noise_variance)
        llr = np.stack(
            (equalized.real * scale, equalized.imag * scale), axis=0
        ).astype(np.float32, copy=False)
        if not np.isfinite(equalized).all() or not np.isfinite(llr).all():
            raise ReplayError(f"{frame.source.path}: receiver DSP produced non-finite output")
        return ReceiverDSPResult(
            equalized_grid=equalized,
            llr=llr,
            channel_grid=channel_grid,
        )


class ReplaySource:
    """Ordered replay source for one Dataset node/receiver role."""

    def __init__(
        self,
        dataset: DatasetLoader | str | Path,
        node_id: str,
        role: str,
        mode: ReplayMode | str,
        *,
        start: int = 0,
        count: Optional[int] = None,
    ):
        if role not in _RECEIVER_ROLES:
            raise ReplayError(
                f"role {role!r} is not a communication receiver role; "
                f"expected one of {sorted(_RECEIVER_ROLES)}"
            )
        if start < 0:
            raise ValueError("start must be non-negative")
        if count is not None and count < 1:
            raise ValueError("count must be positive when provided")
        try:
            self.mode = mode if isinstance(mode, ReplayMode) else ReplayMode(mode)
        except ValueError as exc:
            raise ValueError(f"unsupported replay mode: {mode!r}") from exc

        self.loader = dataset if isinstance(dataset, DatasetLoader) else DatasetLoader(dataset)
        status = self.loader.manifest.get("status")
        if status not in {
            schema.DATASET_STATUS_COMPLETE,
            schema.DATASET_STATUS_COMPLETE_WITH_DROPS,
        }:
            raise ReplayError(f"dataset status {status!r} is not replayable")
        frames = self.loader.list_frames(node_id=node_id, role=role)
        if not frames:
            raise ReplayError(f"dataset has no frames for node={node_id!r}, role={role!r}")
        selected = frames[start:] if count is None else frames[start : start + count]
        if not selected:
            raise ReplayError(
                f"replay selection is empty: start={start}, count={count}, available={len(frames)}"
            )
        self.node_id = node_id
        self.role = role
        self._frames = tuple(selected)

    def __len__(self) -> int:
        return len(self._frames)

    def __iter__(self) -> Iterator[ReplayedFrame]:
        for frame in self._frames:
            yield replay_frame(frame, self.mode)


def replay_frame(frame: OfflineFrame, mode: ReplayMode | str) -> ReplayedFrame:
    """Replay one communication RX frame from IQ or its recorded grid."""

    try:
        replay_mode = mode if isinstance(mode, ReplayMode) else ReplayMode(mode)
    except ValueError as exc:
        raise ValueError(f"unsupported replay mode: {mode!r}") from exc
    role = frame.metadata.get("role")
    if role not in _RECEIVER_ROLES:
        raise ReplayError(f"{frame.path}: role {role!r} is not replayable by receiver DSP")

    fft_size, cp_length, symbol_count = _ofdm_shape(frame)
    if replay_mode is ReplayMode.GRID:
        grid = frame.load_npy("rx_symbol_grid", required=True)
        if grid is None:
            raise ReplayError(f"{frame.path}: missing rx_symbol_grid")
        normalized = _validate_grid(np.asarray(grid), fft_size, symbol_count, frame.path)
        offset, count = _grid_active_window(frame, fft_size, cp_length, symbol_count)
        return ReplayedFrame(
            source=frame,
            mode=replay_mode,
            grid=normalized,
            active_window_offset_samples=offset,
            active_window_sample_count=count,
        )

    iq = frame.load_iq("rx_raw_iq", required=True)
    if iq is None:
        raise ReplayError(f"{frame.path}: missing rx_raw_iq")
    samples = np.asarray(iq)
    if not np.isfinite(samples).all():
        raise ReplayError(f"{frame.path}: replay IQ contains non-finite values")
    offset, count = _active_window(
        frame,
        samples.size,
        fft_size,
        cp_length,
        symbol_count,
    )
    symbol_length = fft_size + cp_length
    active = samples[offset : offset + count].reshape(symbol_count, symbol_length)
    body = active[:, cp_length:]
    grid = (np.fft.fft(body, axis=1) / np.sqrt(fft_size)).T.astype(
        np.complex64, copy=False
    )
    return ReplayedFrame(
        source=frame,
        mode=replay_mode,
        grid=grid,
        active_window_offset_samples=offset,
        active_window_sample_count=count,
    )


def compare_iq_and_grid(
    frame: OfflineFrame,
    *,
    rtol: float = 3.0e-5,
    atol: float = 3.0e-5,
) -> dict[str, float | bool]:
    """Compare IQ replay with the saved post-FFT/pre-equalizer grid."""

    iq = replay_frame(frame, ReplayMode.IQ).grid
    grid = replay_frame(frame, ReplayMode.GRID).grid
    delta = np.asarray(iq, dtype=np.complex128) - np.asarray(grid, dtype=np.complex128)
    max_abs_error = float(np.max(np.abs(delta))) if delta.size else 0.0
    rms_error = float(np.sqrt(np.mean(np.abs(delta) ** 2))) if delta.size else 0.0
    return {
        "allclose": bool(np.allclose(iq, grid, rtol=rtol, atol=atol)),
        "max_abs_error": max_abs_error,
        "rms_error": rms_error,
    }


def run_replay(
    source: ReplaySource,
    adapter: Optional[ReceiverDSPAdapter] = None,
    *,
    compare_recorded_grid: bool = False,
    rtol: float = 3.0e-5,
    atol: float = 3.0e-5,
) -> dict[str, Any]:
    """Run an ordered replay and return a JSON-serializable regression report."""

    frame_count = 0
    grid_values = 0
    llr_values = 0
    first_index: Optional[int] = None
    last_index: Optional[int] = None
    max_abs_error = 0.0
    max_rms_error = 0.0
    comparisons = 0
    allclose = True

    if adapter is not None and not isinstance(adapter, ReceiverDSPAdapter):
        raise TypeError("adapter does not implement ReceiverDSPAdapter")
    for replayed in source:
        frame_count += 1
        grid_values += int(replayed.grid.size)
        index = replayed.local_capture_index
        first_index = index if first_index is None else first_index
        last_index = index
        if adapter is not None:
            output = adapter.process(replayed)
            if output.equalized_grid.shape != replayed.grid.shape:
                raise ReplayError(
                    f"{replayed.source.path}: adapter equalized-grid shape mismatch"
                )
            if output.llr.shape != (2, *replayed.grid.shape):
                raise ReplayError(f"{replayed.source.path}: adapter LLR shape mismatch")
            llr_values += int(output.llr.size)
        if compare_recorded_grid:
            recorded = replayed.source.load_npy("rx_symbol_grid", required=True)
            if recorded is None:
                raise ReplayError(f"{replayed.source.path}: missing recorded grid")
            delta = np.asarray(replayed.grid, dtype=np.complex128) - np.asarray(
                recorded, dtype=np.complex128
            )
            current_max = float(np.max(np.abs(delta))) if delta.size else 0.0
            current_rms = (
                float(np.sqrt(np.mean(np.abs(delta) ** 2))) if delta.size else 0.0
            )
            max_abs_error = max(max_abs_error, current_max)
            max_rms_error = max(max_rms_error, current_rms)
            allclose = allclose and bool(
                np.allclose(replayed.grid, recorded, rtol=rtol, atol=atol)
            )
            comparisons += 1

    return {
        "dataset_id": source.loader.manifest.get("dataset_id"),
        "dataset_status": source.loader.manifest.get("status"),
        "node_id": source.node_id,
        "role": source.role,
        "mode": source.mode.value,
        "adapter": None if adapter is None else adapter.name,
        "frames": frame_count,
        "first_local_capture_index": first_index,
        "last_local_capture_index": last_index,
        "grid_values": grid_values,
        "llr_values": llr_values,
        "recorded_grid_comparisons": comparisons,
        "recorded_grid_allclose": allclose if comparisons else None,
        "max_abs_error": max_abs_error if comparisons else None,
        "max_rms_error": max_rms_error if comparisons else None,
    }


def _ofdm_shape(frame: OfflineFrame) -> tuple[int, int, int]:
    ofdm = frame.metadata.get("ofdm")
    if not isinstance(ofdm, Mapping):
        raise ReplayError(f"{frame.path}: missing OFDM metadata")
    values = []
    for key in ("fft_size", "cp_length", "num_symbols"):
        value = ofdm.get(key)
        if not isinstance(value, int):
            raise ReplayError(f"{frame.path}: ofdm.{key} must be an integer")
        values.append(value)
    fft_size, cp_length, symbol_count = values
    if fft_size <= 0 or cp_length < 0 or symbol_count <= 0 or cp_length > fft_size:
        raise ReplayError(f"{frame.path}: invalid OFDM dimensions {values}")
    return fft_size, cp_length, symbol_count


def _validate_grid(
    grid: np.ndarray, fft_size: int, symbol_count: int, path: Path
) -> np.ndarray:
    if grid.shape != (fft_size, symbol_count):
        raise ReplayError(
            f"{path}: replay grid shape {grid.shape} does not match "
            f"({fft_size}, {symbol_count})"
        )
    if not np.issubdtype(grid.dtype, np.complexfloating):
        raise ReplayError(f"{path}: replay grid must be complex")
    if not np.isfinite(grid).all():
        raise ReplayError(f"{path}: replay grid contains non-finite values")
    return np.asarray(grid, dtype=np.complex64)


def _active_window(
    frame: OfflineFrame,
    iq_size: int,
    fft_size: int,
    cp_length: int,
    symbol_count: int,
) -> tuple[int, int]:
    expected = symbol_count * (fft_size + cp_length)
    period = frame.metadata.get("duplex_period")
    offset = 0
    count = expected
    if isinstance(period, Mapping):
        period_offset = period.get("active_window_offset_samples")
        period_count = period.get("active_window_sample_count")
        if isinstance(period_offset, int) and isinstance(period_count, int) and period_count > 0:
            offset = period_offset
            count = period_count
    if offset < 0 or count != expected or offset + count > iq_size:
        raise ReplayError(
            f"{frame.path}: IQ active window offset/count ({offset}, {count}) "
            f"is incompatible with {symbol_count} OFDM symbols and {iq_size} samples"
        )
    return offset, count


def _grid_active_window(
    frame: OfflineFrame,
    fft_size: int,
    cp_length: int,
    symbol_count: int,
) -> tuple[int, int]:
    expected = symbol_count * (fft_size + cp_length)
    period = frame.metadata.get("duplex_period")
    if not isinstance(period, Mapping):
        return 0, expected
    offset = period.get("active_window_offset_samples")
    count = period.get("active_window_sample_count")
    if isinstance(offset, int) and isinstance(count, int) and count > 0:
        if offset < 0 or count != expected:
            raise ReplayError(
                f"{frame.path}: grid replay duplex window ({offset}, {count}) "
                f"does not match {symbol_count} OFDM symbols"
            )
        return offset, count
    return 0, expected


def _expand_channel(
    channel: np.ndarray,
    anchors: Optional[np.ndarray],
    grid_shape: tuple[int, ...],
    path: Path,
) -> np.ndarray:
    if len(grid_shape) != 2:
        raise ReplayError(f"{path}: receiver grid must be two-dimensional")
    fft_size, symbol_count = grid_shape
    if channel.ndim == 1:
        if channel.shape != (fft_size,):
            raise ReplayError(f"{path}: one-dimensional channel shape is invalid")
        return np.repeat(
            np.asarray(channel, dtype=np.complex64)[:, None], symbol_count, axis=1
        )
    if channel.ndim != 2 or channel.shape[1] != fft_size:
        raise ReplayError(f"{path}: channel_est shape {channel.shape} is invalid")
    if anchors is None or anchors.shape != (channel.shape[0],):
        raise ReplayError(f"{path}: channel anchors do not match channel_est")
    anchor_values = np.asarray(anchors, dtype=np.int64)
    if (
        anchor_values.size == 0
        or np.any(anchor_values < 0)
        or np.any(anchor_values >= symbol_count)
        or np.any(np.diff(anchor_values) <= 0)
    ):
        raise ReplayError(f"{path}: channel anchors must be strictly increasing in-frame indices")

    symbols = np.arange(symbol_count, dtype=np.float64)
    channel64 = np.asarray(channel, dtype=np.complex64)
    expanded = np.empty((fft_size, symbol_count), dtype=np.complex64)
    for subcarrier in range(fft_size):
        expanded[subcarrier].real = np.interp(
            symbols, anchor_values, channel64[:, subcarrier].real
        )
        expanded[subcarrier].imag = np.interp(
            symbols, anchor_values, channel64[:, subcarrier].imag
        )
    return expanded


__all__ = [
    "ReplayError",
    "ReplayMode",
    "ReplayedFrame",
    "ReplaySource",
    "ReceiverDSPAdapter",
    "ReceiverDSPResult",
    "ReferenceQpskReceiverDSPAdapter",
    "replay_frame",
    "compare_iq_and_grid",
    "run_replay",
]
