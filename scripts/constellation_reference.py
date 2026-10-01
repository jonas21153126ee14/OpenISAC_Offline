"""Unit-energy reference geometry, matching src/power_control/Constellation.cpp.

These are theoretical locations only, never reconstructed received samples.
Kept NumPy-only so the live viewer needs no offline-analysis dependencies.
"""
from __future__ import annotations
import math
import numpy as np

def _gray_to_binary(gray: int) -> int:
    value = gray
    while gray:
        gray >>= 1
        value ^= gray
    return value


def _finish_constellation(symbols: np.ndarray) -> np.ndarray:
    values = np.asarray(symbols, dtype=np.complex128)
    values = values - np.mean(values)
    energy = float(np.mean(np.abs(values) ** 2))
    if not math.isfinite(energy) or energy <= 0.0:
        raise ValueError("constellation has invalid average energy")
    return values / math.sqrt(energy)


def _square_qam(bits_per_symbol: int) -> np.ndarray:
    axis_bits = bits_per_symbol // 2
    side = 1 << axis_bits
    mask = side - 1
    symbols = np.empty(1 << bits_per_symbol, dtype=np.complex128)
    for label in range(symbols.size):
        i_level = (side - 1) - 2 * _gray_to_binary((label >> axis_bits) & mask)
        q_level = (side - 1) - 2 * _gray_to_binary(label & mask)
        symbols[label] = complex(i_level, q_level)
    return _finish_constellation(symbols)


def _apsk(
    bits_per_symbol: int,
    points_per_ring: tuple[int, ...],
    radii: tuple[float, ...],
    phase_degrees: tuple[float, ...] | None = None,
) -> np.ndarray:
    if phase_degrees is not None and len(phase_degrees) != len(radii):
        raise ValueError("APSK phase count does not match ring count")
    symbols: list[complex] = []
    for ring, radius in enumerate(radii):
        count = points_per_ring[ring]
        phase_offset = (
            (0.0 if ring % 2 == 0 else math.pi / count)
            if phase_degrees is None
            else math.radians(phase_degrees[ring])
        )
        for index in range(count):
            phase = 2.0 * math.pi * index / count + phase_offset
            symbols.append(complex(radius * math.cos(phase), radius * math.sin(phase)))
    if len(symbols) != 1 << bits_per_symbol:
        raise ValueError("APSK ring population does not match bit width")
    return _finish_constellation(np.asarray(symbols))


def _table_i_apsk(
    bits_per_symbol: int,
    alpha_m: int,
    b: float,
    c: float,
    phase_degrees: tuple[float, ...] | None = None,
) -> np.ndarray:
    point_count = 1 << bits_per_symbol
    ring_count = math.floor(math.sqrt((1 << (bits_per_symbol + 1)) / alpha_m))
    points_per_ring = [alpha_m * ring for ring in range(1, ring_count + 1)]
    points_per_ring[-1] = point_count - sum(points_per_ring[:-1])
    radii = [ring - c * math.sqrt(ring) + b for ring in range(1, ring_count + 1)]
    if any(count <= 0 for count in points_per_ring) or any(
        right <= left for left, right in zip(radii, radii[1:])
    ):
        raise ValueError("invalid Table-I APSK geometry")
    phases = (0.0,) * ring_count if phase_degrees is None else phase_degrees
    return _apsk(
        bits_per_symbol, tuple(points_per_ring), tuple(radii), tuple(phases)
    )


# Must mirror src/power_control/Constellation.cpp exactly.
CONSTELLATION_POINTS = {
    "QPSK": _square_qam(2),
    "16QAM": _square_qam(4),
    "64QAM": _square_qam(6),
    "256QAM": _square_qam(8),
    "8APSK": _apsk(3, (4, 4), (1.0, 2.85)),
    "16APSK": _apsk(4, (4, 12), (1.0, 1.90)),
    "32APSK": _apsk(5, (8, 8, 16), (1.0, 1.50, 2.00)),
    "A-64APSK": _table_i_apsk(6, 16, 0.50, 0.0),
    "B-64APSK": _table_i_apsk(6, 5, 0.50, 0.75),
    "C-64APSK": _table_i_apsk(6, 5, 1.25, 2.0),
    "D-16APSK": _table_i_apsk(4, 4, 1.0, 0.75),
    "E-16APSK": _table_i_apsk(4, 5, 0.50, 1.25),
    "F-16APSK": _table_i_apsk(4, 8, 0.25, 0.75),
    "B-64APSK-offset": _table_i_apsk(
        6, 5, 0.50, 0.75, (0.0, 18.0, 12.0, 9.0, 12.8571428571)
    ),
    "C-64APSK-offset": _table_i_apsk(
        6, 5, 1.25, 2.0, (0.0, 18.0, 12.0, 9.0, 12.8571428571)
    ),
    "D-16APSK-offset": _table_i_apsk(4, 4, 1.0, 0.75, (0.0, 15.0)),
}
