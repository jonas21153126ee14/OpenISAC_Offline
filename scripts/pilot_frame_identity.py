"""Decode a CRC-protected pilot identity without using either computer's time.

Symbols 3/4 are adjacent known-pilot symbols. Comb pilots estimate their common
phase difference. Five frequency repetitions vote per BPSK sign. Invalid CRC,
ambiguous signs, zero IDs and unmarked fallback frames are never matched.
"""
import struct
import zlib
import numpy as np

WORD_BITS = 176
REPETITIONS = 5
CARRIER_COUNT = WORD_BITS * REPETITIONS


def active_carriers(fft_size, active_count=0, dc_guard_bins_per_side=0):
    """The transmitted grid definition, including explicit DC/edge nulls."""
    k = np.arange(fft_size)
    if dc_guard_bins_per_side < 0 or (dc_guard_bins_per_side and dc_guard_bins_per_side >= active_count // 2):
        raise ValueError('Invalid dc_guard_bins_per_side')
    if active_count == 0:
        return k
    if active_count <= 0 or active_count >= fft_size or (active_count % 2 and active_count != fft_size - 1):
        raise ValueError('Invalid dc_null_active_subcarriers')
    distance = np.minimum(k, fft_size - k)
    edge = fft_size // 2 if active_count == fft_size - 1 else active_count // 2
    return k[(distance > dc_guard_bins_per_side) & (distance <= edge)]


def decode(grid, comb_pilots, minimum_confidence=0.25, active_count=0, dc_guard_bins_per_side=0):
    grid = np.asarray(grid)
    if grid.ndim != 2 or grid.shape[1] <= 4 or not np.isfinite(grid[:, 3:5]).all():
        return None
    comb = np.asarray(comb_pilots, dtype=int)
    active = active_carriers(grid.shape[0], active_count, dc_guard_bins_per_side)
    if not set(comb).issubset(active):
        return None
    carriers = np.asarray([k for k in active if k not in set(comb)], dtype=int)
    if carriers.size < CARRIER_COUNT or comb.size < 2:
        return None
    differential = grid[:, 4] * np.conj(grid[:, 3])
    phase_reference = differential[comb].sum()
    if abs(phase_reference) < 1e-15:
        return None
    rotated = differential[carriers[:CARRIER_COUNT]] * np.conj(phase_reference / abs(phase_reference))
    rows = rotated.reshape(REPETITIONS, WORD_BITS)
    scores = rows.real.sum(axis=0)
    confidence = np.abs(scores) / np.maximum(np.abs(rows).sum(axis=0), 1e-30)
    if float(confidence.min()) < minimum_confidence:
        return None
    word = np.packbits(scores < 0, bitorder='big').tobytes()
    magic, session, frame, crc = struct.unpack('>HQQI', word)
    if magic != 0xd3a5 or session == 0 or frame == 0 or zlib.crc32(word[:18]) != crc:
        return None
    return dict(session=f'{session:016x}', frame=frame, minimum_confidence=float(confidence.min()))


def key(marker):
    return None if marker is None else (marker['session'], marker['frame'])
