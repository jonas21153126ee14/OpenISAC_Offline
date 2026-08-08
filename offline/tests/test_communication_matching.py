from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[2]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
_SPEC = importlib.util.spec_from_file_location(
    "analyze_communication_recording", _SCRIPTS / "analyze_communication_recording.py"
)
assert _SPEC is not None and _SPEC.loader is not None
analysis = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = analysis
_SPEC.loader.exec_module(analysis)


class _Frame:
    def __init__(self, name: str, *, time_ns: int, air_seq: int, tx=None, rx=None):
        self.path = Path(name)
        self.identity = {"radio_time_ns": time_ns, "air_frame_seq": air_seq}
        self.metadata = {
            "tx_packets": [] if tx is None else [{"packet_sequence": tx}],
            "rx_packets": [] if rx is None else [{"packet_sequence": rx}],
            "ofdm": {
                "fft_size": 1024,
                "cp_length": 128,
                "num_symbols": 100,
                "sample_rate_hz": 50_000_000,
            },
            "rf": {"time_source": "internal"},
        }


class CommunicationMatchingTests(unittest.TestCase):
    def test_packet_sequence_wins_over_misleading_local_air_sequence(self):
        tx0 = _Frame("tx0", time_ns=0, air_seq=100, tx=7)
        tx1 = _Frame("tx1", time_ns=1, air_seq=101, tx=8)
        rx0 = _Frame("rx0", time_ns=2, air_seq=100, rx=8)
        rx1 = _Frame("rx1", time_ns=3, air_seq=101, rx=7)
        matches = analysis._match_by_packet_sequence([tx0, tx1], [rx0, rx1])
        self.assertEqual(
            {(tx.path.name, rx.path.name) for tx, rx in matches},
            {("tx0", "rx1"), ("tx1", "rx0")},
        )

    def test_sim_radio_time_accepts_constant_process_start_offset(self):
        tx = [_Frame(f"tx{i}", time_ns=i * 10_000_000, air_seq=i) for i in range(4)]
        rx = [
            _Frame(f"rx{i}", time_ns=5_000_000 + i * 10_000_000, air_seq=900 + i)
            for i in range(4)
        ]
        backends = {frame.path: "sim" for frame in tx + rx}
        matches, detail = analysis._match_by_radio_time(tx, rx, backends)
        self.assertEqual(len(matches), 4)
        self.assertTrue(detail["accepted"])
        self.assertEqual(detail["median_offset_ns"], 5_000_000.0)

    def test_packet_anchor_extends_only_the_same_physical_time_offset(self):
        anchor_tx = _Frame("anchor_tx", time_ns=10_000_000, air_seq=1, tx=77)
        anchor_rx = _Frame("anchor_rx", time_ns=13_000_000, air_seq=900, rx=77)
        tx = [_Frame(f"tx{i}", time_ns=20_000_000 + i * 10_000_000, air_seq=i) for i in range(2)]
        rx = [
            _Frame("unrelated", time_ns=21_000_000, air_seq=1000),
            _Frame("rx0", time_ns=23_000_000, air_seq=1001),
            _Frame("rx1", time_ns=33_000_000, air_seq=1002),
        ]
        matches, detail = analysis._match_by_anchored_radio_time(
            tx, rx, [(anchor_tx, anchor_rx)]
        )
        self.assertEqual(
            [(left.path.name, right.path.name) for left, right in matches],
            [("tx0", "rx0"), ("tx1", "rx1")],
        )
        self.assertTrue(detail["accepted"])


if __name__ == "__main__":
    unittest.main()
