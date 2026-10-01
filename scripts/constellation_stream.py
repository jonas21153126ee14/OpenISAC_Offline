"""Bounded state and strict decoding for the UE constellation display wire v1.

Multipart: [legacy complex64 FFT, UTF-8 JSON metadata, packed LE samples].
Each sample is (uint32 subcarrier, float32 power, float32 I, float32 Q).
The backend repeats the latest sample batch of every previously seen type;
frame IDs prevent duplicates from accumulating or refreshing a frozen plot.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
import time

import numpy as np

MAX_POINTS = 4096
MAX_BATCH = 256
MAX_TYPES = 16
MAX_FFT = 65536
SAMPLE_DTYPE = np.dtype([("subcarrier", "<u4"), ("power", "<f4"), ("i", "<f4"), ("q", "<f4")])


def _integer(value, name, low=0, high=(1 << 64) - 1):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"invalid {name}")
    return value


def _plan_id(value):
    return None if value is None else _integer(value, "plan_id")


def decode_message(parts):
    if len(parts) == 1:
        if not parts[0] or len(parts[0]) % 8 or len(parts[0]) > MAX_FFT * 8:
            raise ValueError("invalid legacy IQ length")
        return None, np.frombuffer(parts[0], dtype="<c8"), []
    if len(parts) != 3 or len(parts[1]) > 4_000_000 or len(parts[2]) > MAX_TYPES * MAX_BATCH * 16:
        raise ValueError("invalid multipart constellation message")
    meta = json.loads(parts[1])
    if not isinstance(meta, dict) or meta.get("format") != "openisac.constellation" or meta.get("version") != 1:
        raise ValueError("unsupported constellation stream version")
    fft = _integer(meta["fft_size"], "fft_size", 1, MAX_FFT)
    if len(parts[0]) != fft * 8 or len(parts[2]) % 16:
        raise ValueError("IQ/sample lengths do not match metadata")
    if not isinstance(meta["session"], str) or not 1 <= len(meta["session"]) <= 128:
        raise ValueError("invalid session")
    _integer(meta["frame"], "frame")
    _integer(meta["time_ns"], "time_ns")
    catalog = meta["catalog"]
    if not isinstance(catalog, dict) or not 1 <= len(catalog) <= MAX_TYPES:
        raise ValueError("invalid constellation catalog")
    for key, name in catalog.items():
        if key not in {str(i) for i in range(1, MAX_TYPES + 1)} or not isinstance(name, str) or not 1 <= len(name) <= 64:
            raise ValueError("invalid constellation name/id")
    for name in ("data_indices", "pilot_indices"):
        values = meta[name]
        if not isinstance(values, list) or len(values) > fft:
            raise ValueError(f"invalid {name}")
        for v in values:
            _integer(v, name, 0, fft - 1)
        if len(set(values)) != len(values):
            raise ValueError(f"duplicate {name}")
    if set(meta["data_indices"]) & set(meta["pilot_indices"]):
        raise ValueError("data and pilot bins overlap")
    data_bins = np.asarray(meta["data_indices"], dtype=np.uint32)
    allocation = meta["allocation"]
    if allocation is not None:
        _plan_id(allocation["plan_id"])
        _integer(allocation["frame"], "allocation frame", 0, meta["frame"])
        _integer(allocation["time_ns"], "allocation time")
        ids = allocation["constellation_ids"]
        power = np.asarray(allocation["power_linear"], dtype=float)
        if len(ids) != len(meta["data_indices"]) or power.shape != (len(ids),):
            raise ValueError("allocation dimensions do not match data bins")
        if any(str(_integer(v, "constellation id", 1, MAX_TYPES)) not in catalog for v in ids):
            raise ValueError("unknown allocation constellation")
        if not np.all(np.isfinite(power) & (power > 0)):
            raise ValueError("invalid allocation power")
    records = np.frombuffer(parts[2], dtype=SAMPLE_DTYPE)
    groups, seen, cursor = [], set(), 0
    if not isinstance(meta["groups"], list) or len(meta["groups"]) > MAX_TYPES:
        raise ValueError("too many groups")
    for group in meta["groups"]:
        cid = _integer(group["id"], "constellation id", 1, MAX_TYPES)
        if cid in seen or str(cid) not in catalog:
            raise ValueError("duplicate/unknown constellation")
        seen.add(cid)
        _plan_id(group["plan_id"])
        _integer(group["plan_tag"], "plan_tag", 0, 255)
        _integer(group["frame"], "group frame", 0, meta["frame"])
        _integer(group["time_ns"], "group time")
        count = _integer(group["count"], "count", 1, MAX_BATCH)
        offset = _integer(group["offset"], "offset", 0, len(records))
        if offset != cursor or offset + count > len(records):
            raise ValueError("invalid sample range")
        samples = records[offset:offset + count]
        if not np.all(np.isin(samples["subcarrier"], data_bins)):
            raise ValueError("payload sample outside data bins")
        if not np.all(np.isfinite(samples["power"]) & (samples["power"] > 0)):
            raise ValueError("invalid sample power")
        if not np.all(np.isfinite(samples["i"]) & np.isfinite(samples["q"])):
            raise ValueError("invalid payload IQ")
        groups.append((group, samples))
        cursor += count
    if cursor != len(records):
        raise ValueError("unreferenced samples")
    return meta, np.frombuffer(parts[0], dtype="<c8"), groups


@dataclass
class ConstellationHistory:
    name: str
    plan_id: int | None
    plan_tag: int
    frame: int
    time_ns: int
    received_at: float
    source_age: float
    _samples: np.ndarray = field(default_factory=lambda: np.empty(MAX_POINTS, dtype=SAMPLE_DTYPE), repr=False)
    _plan_ids: np.ndarray = field(default_factory=lambda: np.empty(MAX_POINTS, dtype=object), repr=False)
    count: int = 0
    next_slot: int = 0

    @property
    def samples(self):
        # Physical slot order is intentional: unchanged points stay in place.
        return self._samples[:self.count]

    @property
    def plan_ids(self):
        return self._plan_ids[:self.count]

    def append(self, samples, plan_id):
        samples = samples[-MAX_POINTS:]
        count = len(samples)
        first = min(count, MAX_POINTS - self.next_slot)
        token = "legacy QPSK" if plan_id is None else str(plan_id)
        self._samples[self.next_slot:self.next_slot + first] = samples[:first]
        self._plan_ids[self.next_slot:self.next_slot + first] = token
        if first < count:
            self._samples[:count - first] = samples[first:]
            self._plan_ids[:count - first] = token
        self.count = min(MAX_POINTS, self.count + count)
        self.next_slot = (self.next_slot + count) % MAX_POINTS

    def values(self, normalized=False):
        iq = self.samples["i"].astype(np.float64) + 1j * self.samples["q"]
        return iq / np.sqrt(self.samples["power"].astype(np.float64)) if normalized else iq

    def age(self, now):
        return max(0.0, now - self.received_at) + self.source_age


class ConstellationState:
    def __init__(self):
        self.reset()

    def reset(self):
        self.session = None
        self.frame = -1
        self.meta = None
        self.overview = np.empty(0, dtype=np.complex64)
        self.histories = {}
        self.last_received = None
        self.cutoff = -1

    def clear(self):
        # Repeated dormant snapshots must not resurrect a manually cleared card.
        self.histories.clear()
        self.cutoff = self.frame

    def ingest(self, parts, now=None):
        now = time.monotonic() if now is None else now
        meta, overview, groups = decode_message(parts)  # Validate atomically first.
        session = meta["session"] if meta else "legacy"
        reset = self.session != session
        if reset:
            self.reset()
            self.session = session
        if meta and meta["frame"] <= self.frame:
            return reset, set()
        self.meta = meta
        self.overview = overview
        self.last_received = now
        self.frame = meta["frame"] if meta else self.frame + 1
        changed = set()
        for group, samples in groups:
            cid, seq = group["id"], group["frame"]
            old = self.histories.get(cid)
            if seq <= self.cutoff or (old and seq <= old.frame):
                continue
            age = max(0, meta["time_ns"] - group["time_ns"]) / 1e9
            if old is None:
                old = ConstellationHistory(meta["catalog"][str(cid)], group["plan_id"],
                    group["plan_tag"], seq, group["time_ns"], now, age)
                self.histories[cid] = old
            old.append(samples, group["plan_id"])
            old.plan_id, old.plan_tag = group["plan_id"], group["plan_tag"]
            old.frame, old.time_ns, old.received_at, old.source_age = seq, group["time_ns"], now, age
            changed.add(cid)
        return reset, changed
