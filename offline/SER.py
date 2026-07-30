"""Communication symbol error rate and error-vector magnitude metrics."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np

from .BER import (
    TRANSMITTER_GROUND_TRUTH,
    MetricResult,
    _aligned_pair,
    _validate_provenance,
)


@dataclass(frozen=True)
class EvmResult(MetricResult):
    """RMS EVM plus its power terms and decibel representation."""

    evm_db: float


def symbol_error_rate(
    reference_symbols: Sequence[int] | np.ndarray,
    received_symbols: Sequence[int] | np.ndarray,
    *,
    provenance: str = TRANSMITTER_GROUND_TRUTH,
    allow_non_ground_truth: bool = False,
    length_policy: str = "strict",
) -> MetricResult:
    """Return SER for QPSK indices or arbitrary discrete symbol labels."""

    _validate_provenance(provenance, allow_non_ground_truth)
    reference, received = _aligned_pair(
        reference_symbols, received_symbols, length_policy=length_policy
    )
    errors = int(np.count_nonzero(reference != received))
    denominator = int(reference.size)
    return MetricResult(errors, denominator, errors / denominator)


def error_vector_magnitude(
    reference_symbols: Sequence[complex] | np.ndarray,
    received_symbols: Sequence[complex] | np.ndarray,
    *,
    provenance: str = TRANSMITTER_GROUND_TRUTH,
    allow_non_ground_truth: bool = False,
    length_policy: str = "strict",
) -> EvmResult:
    """Return RMS EVM.

    ``numerator`` is total squared error, ``denominator`` is total reference
    energy, and ``rate`` is ``sqrt(numerator / denominator)``.
    """

    _validate_provenance(provenance, allow_non_ground_truth)
    reference, received = _aligned_pair(
        reference_symbols, received_symbols, length_policy=length_policy
    )
    reference = reference.astype(np.complex128, copy=False)
    received = received.astype(np.complex128, copy=False)
    if not np.all(np.isfinite(reference)) or not np.all(np.isfinite(received)):
        raise ValueError("EVM inputs must contain only finite values")

    numerator = float(np.vdot(received - reference, received - reference).real)
    denominator = float(np.vdot(reference, reference).real)
    if denominator <= 0.0:
        raise ValueError("EVM reference energy must be greater than zero")
    rate = math.sqrt(max(0.0, numerator / denominator))
    evm_db = -math.inf if rate == 0.0 else 20.0 * math.log10(rate)
    return EvmResult(numerator, denominator, rate, evm_db)


ser = symbol_error_rate
evm = error_vector_magnitude


__all__ = [
    "EvmResult",
    "symbol_error_rate",
    "error_vector_magnitude",
    "ser",
    "evm",
]
