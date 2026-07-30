"""Communication bit, block, and packet error metrics.

The reference vector is transmitter ground truth by default.  Callers must
explicitly opt in before using receiver decisions or synthetic data as the
reference, which prevents accidentally measuring a receiver against itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

import numpy as np


TRANSMITTER_GROUND_TRUTH = "transmitter_ground_truth"
_LENGTH_POLICIES = {"strict", "truncate"}


@dataclass(frozen=True)
class MetricResult:
    """A metric value together with the exact counts used to calculate it."""

    numerator: int | float
    denominator: int | float
    rate: float


def _validate_provenance(provenance: str, allow_non_ground_truth: bool) -> None:
    if not isinstance(provenance, str) or not provenance:
        raise ValueError("reference provenance must be a non-empty string")
    if provenance != TRANSMITTER_GROUND_TRUTH and not allow_non_ground_truth:
        raise ValueError(
            "reference provenance must be 'transmitter_ground_truth'; "
            "set allow_non_ground_truth=True to override intentionally"
        )


def _validate_policy(length_policy: str) -> None:
    if length_policy not in _LENGTH_POLICIES:
        raise ValueError("length_policy must be 'strict' or 'truncate'")


def _as_vector(values: Sequence[object] | np.ndarray, name: str) -> np.ndarray:
    if isinstance(values, (bytes, bytearray, memoryview)):
        return np.frombuffer(values, dtype=np.uint8)
    result = np.asarray(values)
    if result.ndim == 0:
        raise ValueError(f"{name} must be a one-dimensional sequence")
    return result.reshape(-1)


def _aligned_pair(
    reference: Sequence[object] | np.ndarray,
    received: Sequence[object] | np.ndarray,
    *,
    length_policy: str,
) -> tuple[np.ndarray, np.ndarray]:
    _validate_policy(length_policy)
    reference_array = _as_vector(reference, "reference")
    received_array = _as_vector(received, "received")
    if length_policy == "strict" and reference_array.size != received_array.size:
        raise ValueError(
            "reference and received lengths differ "
            f"({reference_array.size} != {received_array.size})"
        )
    count = min(reference_array.size, received_array.size)
    if count == 0:
        raise ValueError("metric input must contain at least one value")
    return reference_array[:count], received_array[:count]


def bit_error_rate(
    reference_bits: Sequence[int] | np.ndarray,
    received_bits: Sequence[int] | np.ndarray,
    *,
    provenance: str = TRANSMITTER_GROUND_TRUTH,
    allow_non_ground_truth: bool = False,
    length_policy: str = "strict",
) -> MetricResult:
    """Return BER using one array element per bit (0 or 1)."""

    _validate_provenance(provenance, allow_non_ground_truth)
    reference, received = _aligned_pair(
        reference_bits, received_bits, length_policy=length_policy
    )
    if not np.all((reference == 0) | (reference == 1)):
        raise ValueError("reference_bits contains values other than 0 or 1")
    if not np.all((received == 0) | (received == 1)):
        raise ValueError("received_bits contains values other than 0 or 1")
    errors = int(np.count_nonzero(reference != received))
    denominator = int(reference.size)
    return MetricResult(errors, denominator, errors / denominator)


def information_ber(
    reference_bits: Sequence[int] | np.ndarray,
    received_bits: Sequence[int] | np.ndarray,
    **kwargs: object,
) -> MetricResult:
    """BER for uncoded/information bits."""

    return bit_error_rate(reference_bits, received_bits, **kwargs)


def coded_ber(
    reference_coded_bits: Sequence[int] | np.ndarray,
    received_coded_bits: Sequence[int] | np.ndarray,
    **kwargs: object,
) -> MetricResult:
    """BER for the coded bit stream mapped to payload resource elements."""

    return bit_error_rate(reference_coded_bits, received_coded_bits, **kwargs)


def block_error_rate(
    reference_bits: Sequence[int] | np.ndarray,
    received_bits: Sequence[int] | np.ndarray,
    *,
    block_size: int,
    provenance: str = TRANSMITTER_GROUND_TRUTH,
    allow_non_ground_truth: bool = False,
    length_policy: str = "strict",
) -> MetricResult:
    """Return BLER, counting a block as erroneous when any bit differs."""

    if isinstance(block_size, bool) or not isinstance(block_size, int) or block_size <= 0:
        raise ValueError("block_size must be a positive integer")
    _validate_provenance(provenance, allow_non_ground_truth)
    reference, received = _aligned_pair(
        reference_bits, received_bits, length_policy=length_policy
    )
    if not np.all((reference == 0) | (reference == 1)):
        raise ValueError("reference_bits contains values other than 0 or 1")
    if not np.all((received == 0) | (received == 1)):
        raise ValueError("received_bits contains values other than 0 or 1")

    block_errors = 0
    for start in range(0, int(reference.size), block_size):
        if np.any(reference[start : start + block_size] != received[start : start + block_size]):
            block_errors += 1
    block_count = (int(reference.size) + block_size - 1) // block_size
    return MetricResult(block_errors, block_count, block_errors / block_count)


def packet_error_rate(
    reference_packets: Iterable[Sequence[int] | bytes | bytearray | np.ndarray],
    received_packets: Iterable[Sequence[int] | bytes | bytearray | np.ndarray],
    *,
    provenance: str = TRANSMITTER_GROUND_TRUTH,
    allow_non_ground_truth: bool = False,
    length_policy: str = "strict",
) -> MetricResult:
    """Return PER over packet payloads.

    Packet elements are compared as supplied.  Byte strings therefore compare
    payload bytes, while arrays/lists may contain either bytes or bits.
    """

    _validate_provenance(provenance, allow_non_ground_truth)
    _validate_policy(length_policy)
    reference = list(reference_packets)
    received = list(received_packets)
    if length_policy == "strict" and len(reference) != len(received):
        raise ValueError(
            "reference and received packet counts differ "
            f"({len(reference)} != {len(received)})"
        )
    packet_count = min(len(reference), len(received))
    if packet_count == 0:
        raise ValueError("metric input must contain at least one packet")

    packet_errors = 0
    for packet_index in range(packet_count):
        ref_packet = _as_vector(reference[packet_index], "reference packet")
        rx_packet = _as_vector(received[packet_index], "received packet")
        if length_policy == "strict" and ref_packet.size != rx_packet.size:
            raise ValueError(
                f"packet {packet_index} lengths differ "
                f"({ref_packet.size} != {rx_packet.size})"
            )
        element_count = min(ref_packet.size, rx_packet.size)
        if ref_packet.size == 0 and rx_packet.size == 0:
            continue
        if element_count == 0 or np.any(
            ref_packet[:element_count] != rx_packet[:element_count]
        ):
            packet_errors += 1

    return MetricResult(packet_errors, packet_count, packet_errors / packet_count)


# Short names are convenient in notebooks while the descriptive names remain
# the canonical public API.
ber = bit_error_rate
bler = block_error_rate
per = packet_error_rate


__all__ = [
    "TRANSMITTER_GROUND_TRUTH",
    "MetricResult",
    "bit_error_rate",
    "information_ber",
    "coded_ber",
    "block_error_rate",
    "packet_error_rate",
    "ber",
    "bler",
    "per",
]
