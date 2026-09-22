"""OpenISAC-compatible offline channel and Range-Doppler processing.

Dataset grids are stored as ``(subcarrier, ofdm_symbol)`` while sensing
channels and Range-Doppler matrices are stored as ``(slow_time, bin)``.
The functions below make that axis conversion explicit and reproduce the
runtime's symmetric Hamming windows plus unnormalised FFTW transforms.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np


SPEED_OF_LIGHT_MPS = 299_792_458.0

_OPENISAC_MTI_SOS = np.asarray(
    [
        [0.993542, -1.987084, 0.993542, -1.993112, 0.993951],
        [0.981889, -1.963778, 0.981889, -1.981389, 0.982224],
        [0.971190, -1.942380, 0.971190, -1.970564, 0.971395],
        [0.961860, -1.923721, 0.961860, -1.961077, 0.961903],
        [0.954245, -1.908491, 0.954245, -1.953298, 0.954121],
        [0.948614, -1.897228, 0.948614, -1.947526, 0.948346],
        [0.945158, -1.890316, 0.945158, -1.943975, 0.944795],
        [0.971593, -0.971593, 0.0, -0.971389, 0.0],
    ],
    dtype=np.float32,
)


@dataclass(frozen=True)
class RadarProcessingConfig:
    sample_rate_hz: float
    carrier_frequency_hz: float
    fft_size: int
    cp_length: int
    symbol_stride: int = 1
    range_fft_size: Optional[int] = None
    doppler_fft_size: Optional[int] = None
    monostatic: bool = True
    enable_mti: bool = True
    range_window: bool = True
    doppler_window: bool = True
    doppler_fftshift: bool = False
    amplitude_normalization: str = "none"

    def validate(self, symbol_count: int) -> tuple[int, int]:
        if self.sample_rate_hz <= 0.0:
            raise ValueError("sample_rate_hz must be positive")
        if self.carrier_frequency_hz <= 0.0:
            raise ValueError("carrier_frequency_hz must be positive")
        if self.fft_size <= 0 or self.cp_length < 0:
            raise ValueError("fft_size must be positive and cp_length non-negative")
        if self.symbol_stride <= 0:
            raise ValueError("symbol_stride must be positive")
        range_size = self.range_fft_size or self.fft_size
        doppler_size = self.doppler_fft_size or symbol_count
        if range_size < self.fft_size:
            raise ValueError("range_fft_size must be at least fft_size")
        if doppler_size < symbol_count:
            raise ValueError("doppler_fft_size must be at least the slow-time symbol count")
        if self.amplitude_normalization not in {"none", "openisac_backend"}:
            raise ValueError(
                "amplitude_normalization must be 'none' or 'openisac_backend'"
            )
        return range_size, doppler_size


@dataclass(frozen=True)
class RadarResult:
    channel_pre_mti: np.ndarray
    channel_post_mti: np.ndarray
    rd_complex: np.ndarray
    range_axis_m: np.ndarray
    velocity_axis_mps: np.ndarray
    valid_resource_elements: Optional[np.ndarray] = None


class OpenISACMTIFilter:
    """Stateful equivalent of the runtime MTIFilter.

    Reuse one instance across consecutive sensing batches to match the C++
    filter's persistent per-subcarrier state. ``apply_openisac_mti()`` creates
    a fresh instance for independent one-batch analysis.
    """

    def __init__(self, *, steady_state: bool = False) -> None:
        # Older datasets used zero initial state; opt in only when recorded
        # metadata declares the runtime's first-sample constant reference.
        self._steady_state = steady_state
        self._reference: Optional[np.ndarray] = None
        self._state0: Optional[np.ndarray] = None
        self._state1: Optional[np.ndarray] = None

    def reset(self) -> None:
        self._reference = None
        self._state0 = None
        self._state1 = None

    def apply(self, channel: np.ndarray) -> np.ndarray:
        values = np.asarray(channel, dtype=np.complex64)
        if values.ndim != 2:
            raise ValueError("channel must have shape (slow_time, subcarrier)")
        bins = values.shape[1]
        if self._state0 is None:
            self._state0 = np.zeros((len(_OPENISAC_MTI_SOS), bins), dtype=np.complex64)
            self._state1 = np.zeros((len(_OPENISAC_MTI_SOS), bins), dtype=np.complex64)
        elif self._state0.shape[1] != bins:
            raise ValueError(
                "MTI filter subcarrier count changed; call reset() before resizing"
            )

        assert self._state1 is not None
        output = values.copy()
        if self._steady_state and values.shape[0]:
            if self._reference is None:
                self._reference = values[0].copy()
            output -= self._reference
        for stage, (b0, b1, b2, a1, a2) in enumerate(_OPENISAC_MTI_SOS):
            state0 = self._state0[stage]
            state1 = self._state1[stage]
            for row in range(output.shape[0]):
                sample = output[row].copy()
                filtered = sample * b0 + state0
                state0 = sample * b1 - filtered * a1 + state1
                state1 = sample * b2 - filtered * a2
                output[row] = filtered
            self._state0[stage] = state0
            self._state1[stage] = state1
        return output


def estimate_channel(
    rx_symbol_grid: np.ndarray,
    tx_symbol_grid: np.ndarray,
    *,
    valid_mask: Optional[np.ndarray] = None,
    tx_power_floor: float = 1.0e-12,
    input_axes: str = "subcarrier_symbol",
    fft_shift: bool = True,
) -> tuple[np.ndarray, np.ndarray]:
    """Safely remove TX modulation and return ``(slow_time, subcarrier)``.

    ``input_axes='subcarrier_symbol'`` matches Dataset v1 grids. Use
    ``'slow_time_subcarrier'`` for an already transposed runtime-style grid.
    Invalid, non-finite, or near-zero TX resource elements are zeroed and
    reported through the returned boolean mask.
    """

    rx = np.asarray(rx_symbol_grid)
    tx = np.asarray(tx_symbol_grid)
    if rx.shape != tx.shape or rx.ndim != 2:
        raise ValueError("RX and TX grids must be two-dimensional with equal shape")
    if tx_power_floor < 0.0:
        raise ValueError("tx_power_floor must be non-negative")
    if input_axes == "subcarrier_symbol":
        rx = rx.T
        tx = tx.T
        mask = None if valid_mask is None else np.asarray(valid_mask, dtype=bool).T
    elif input_axes == "slow_time_subcarrier":
        mask = None if valid_mask is None else np.asarray(valid_mask, dtype=bool)
    else:
        raise ValueError(
            "input_axes must be 'subcarrier_symbol' or 'slow_time_subcarrier'"
        )
    if mask is not None and mask.shape != tx.shape:
        raise ValueError("valid_mask shape must match the input grids")

    power = np.abs(tx) ** 2
    valid = (
        np.isfinite(rx.real)
        & np.isfinite(rx.imag)
        & np.isfinite(tx.real)
        & np.isfinite(tx.imag)
        & (power >= tx_power_floor)
    )
    if mask is not None:
        valid &= mask

    channel = np.zeros(rx.shape, dtype=np.complex64)
    numerator = rx * np.conj(tx)
    np.divide(numerator, power, out=channel, where=valid)
    if fft_shift:
        channel = np.fft.fftshift(channel, axes=1).astype(np.complex64, copy=False)
        valid = np.fft.fftshift(valid, axes=1)
    return channel, valid


def apply_openisac_mti(channel: np.ndarray) -> np.ndarray:
    """Apply the runtime eight-stage IIR MTI cascade with zero initial state."""

    return OpenISACMTIFilter().apply(channel)


def _symmetric_hamming(length: int) -> np.ndarray:
    if length <= 0:
        raise ValueError("window length must be positive")
    if length == 1:
        return np.ones(1, dtype=np.float32)
    index = np.arange(length, dtype=np.float64)
    return (0.54 - 0.46 * np.cos(2.0 * np.pi * index / (length - 1))).astype(
        np.float32
    )


def _openisac_backend_scale(active_rows: int, active_cols: int) -> float:
    if active_rows <= 0 or active_cols <= 0:
        return 1.0
    range_gain = 0.54 - 0.46 / active_cols if active_cols > 1 else 1.0
    doppler_gain = 0.54 - 0.46 / active_rows if active_rows > 1 else 1.0
    return 1.0 / (active_rows * active_cols * range_gain * doppler_gain)


def range_doppler_from_channel(
    channel_pre_mti: np.ndarray,
    config: RadarProcessingConfig,
    *,
    mti_filter: Optional[OpenISACMTIFilter] = None,
) -> RadarResult:
    """Process a pre-MTI channel using OpenISAC's runtime FFT conventions."""

    pre = np.asarray(channel_pre_mti, dtype=np.complex64)
    if pre.ndim != 2 or pre.shape[0] == 0:
        raise ValueError("channel_pre_mti must have shape (slow_time, bins)")
    if pre.shape[1] < config.fft_size:
        raise ValueError("channel_pre_mti has fewer bins than fft_size")
    symbol_count = pre.shape[0]
    range_size, doppler_size = config.validate(symbol_count)

    active = pre[:, : config.fft_size]
    if config.enable_mti:
        post = (
            mti_filter.apply(active)
            if mti_filter is not None
            else apply_openisac_mti(active)
        )
    else:
        post = active.copy()
    work = np.zeros((doppler_size, range_size), dtype=np.complex64)
    work[:symbol_count, : config.fft_size] = post

    if config.range_window:
        work[:symbol_count, : config.fft_size] *= _symmetric_hamming(
            config.fft_size
        )[None, :]
    if config.doppler_window:
        work[:symbol_count, : config.fft_size] *= _symmetric_hamming(
            symbol_count
        )[:, None]

    # FFTW_BACKWARD is unnormalised; NumPy's inverse FFT divides by N.
    work = np.fft.ifft(work, n=range_size, axis=1) * range_size
    rd = np.fft.fft(work, n=doppler_size, axis=0)
    if config.amplitude_normalization == "openisac_backend":
        rd *= _openisac_backend_scale(symbol_count, config.fft_size)

    symbol_interval_s = (
        (config.fft_size + config.cp_length)
        / config.sample_rate_hz
        * config.symbol_stride
    )
    doppler_hz = np.fft.fftfreq(doppler_size, d=symbol_interval_s)
    if config.doppler_fftshift:
        rd = np.fft.fftshift(rd, axes=0)
        doppler_hz = np.fft.fftshift(doppler_hz)

    propagation_factor = 0.5 if config.monostatic else 1.0
    range_axis = (
        np.arange(range_size, dtype=np.float64)
        * SPEED_OF_LIGHT_MPS
        / config.sample_rate_hz
        * config.fft_size
        / range_size
        * propagation_factor
    )
    velocity_axis = (
        doppler_hz
        * SPEED_OF_LIGHT_MPS
        / config.carrier_frequency_hz
        * propagation_factor
    )
    return RadarResult(
        channel_pre_mti=pre.copy(),
        channel_post_mti=post,
        rd_complex=np.asarray(rd, dtype=np.complex64),
        range_axis_m=range_axis,
        velocity_axis_mps=np.asarray(velocity_axis, dtype=np.float64),
    )


def range_doppler_from_paired_grids(
    rx_symbol_grid: np.ndarray,
    tx_symbol_grid: np.ndarray,
    config: RadarProcessingConfig,
    *,
    valid_mask: Optional[np.ndarray] = None,
    tx_power_floor: float = 1.0e-12,
    input_axes: str = "subcarrier_symbol",
) -> RadarResult:
    """Estimate a safe channel from paired grids and calculate Range-Doppler."""

    channel, valid = estimate_channel(
        rx_symbol_grid,
        tx_symbol_grid,
        valid_mask=valid_mask,
        tx_power_floor=tx_power_floor,
        input_axes=input_axes,
        fft_shift=True,
    )
    result = range_doppler_from_channel(channel, config)
    return RadarResult(
        channel_pre_mti=result.channel_pre_mti,
        channel_post_mti=result.channel_post_mti,
        rd_complex=result.rd_complex,
        range_axis_m=result.range_axis_m,
        velocity_axis_mps=result.velocity_axis_mps,
        valid_resource_elements=valid,
    )
