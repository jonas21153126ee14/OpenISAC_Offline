"""Run: python -m unittest discover -s tests -p test_constellation_stream.py."""
import copy
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import numpy as np

from scripts.constellation_stream import ConstellationState, SAMPLE_DTYPE, decode_message


def message(frame=1, ids=(1, 2), plan=42, session="test", count=256):
    records = np.zeros(count * len(ids), dtype=SAMPLE_DTYPE)
    records["power"], records["i"], records["q"] = 4, 2, -2
    groups = []
    for offset, cid in enumerate(ids):
        records["subcarrier"][offset * count:(offset + 1) * count] = cid
        groups.append(dict(id=cid, plan_id=plan, plan_tag=3, frame=frame,
            time_ns=1_700_000_000_000_000_000 + frame * 50_000_000,
            offset=offset * count, count=count))
    meta = dict(format="openisac.constellation", version=1, session=session, frame=frame,
        time_ns=1_700_000_000_000_000_000 + frame * 50_000_000,
        fft_size=32, catalog={str(i): f"Type {i}" for i in range(1, 17)},
        data_indices=list(range(1, 17)), pilot_indices=[0], allocation=dict(plan_id=plan,
            frame=frame, time_ns=1_700_000_000_000_000_000 + frame * 50_000_000,
            constellation_ids=list(range(1, 17)), power_linear=[4.0] * 16), groups=groups)
    return [np.ones(32, dtype="<c8").tobytes(), json.dumps(meta).encode(), records.tobytes()]


class StateTests(unittest.TestCase):
    def test_all_types_bounded_and_normalized(self):
        state = ConstellationState()
        for frame in range(1, 31):
            state.ingest(message(frame, ids=range(1, 17)), now=frame / 20)
        self.assertEqual(len(state.histories), 16)
        for history in state.histories.values():
            self.assertEqual(len(history.samples), 4096)
            np.testing.assert_array_equal(history.values(), 2 - 2j)
            np.testing.assert_array_equal(history.values(True), 1 - 1j)

    def test_dormant_duplicate_freeze_and_reappearance(self):
        state = ConstellationState()
        parts = message()
        state.ingest(parts, now=10)
        meta = json.loads(parts[1])
        meta["frame"] = 2
        meta["time_ns"] += 50_000_000
        parts[1] = json.dumps(meta).encode()
        state.ingest(parts, now=11)
        self.assertEqual(state.histories[2].frame, 1)
        self.assertEqual(len(state.histories[2].samples), 256)
        self.assertEqual(state.histories[2].age(13), 3)
        state.ingest(message(3, ids=(1,)), now=12)
        self.assertIn(2, state.histories)
        state.ingest(message(4), now=14)
        self.assertEqual(len(state.histories[2].samples), 512)

    def test_plan_reset_only_changed_type(self):
        state = ConstellationState()
        state.ingest(message())
        state.ingest(message(2, ids=(1,), plan=43))
        self.assertEqual(state.histories[1].plan_id, 43)
        self.assertEqual(len(state.histories[1].samples), 256)
        self.assertEqual(state.histories[2].plan_id, 42)

    def test_clear_does_not_resurrect_dormant_snapshots(self):
        state = ConstellationState()
        parts = message()
        state.ingest(parts)
        state.clear()
        meta = json.loads(parts[1])
        meta["frame"] = 2
        parts[1] = json.dumps(meta).encode()
        state.ingest(parts)
        self.assertFalse(state.histories)
        state.ingest(message(3, ids=(2,)))
        self.assertEqual(set(state.histories), {2})

    def test_restart_and_legacy(self):
        state = ConstellationState()
        state.ingest(message(50))
        state.ingest(message(1, ids=(3,), session="restart"))
        self.assertEqual(set(state.histories), {3})
        state.ingest([np.zeros(128, dtype="<c8").tobytes()])
        self.assertIsNone(state.meta)
        self.assertFalse(state.histories)
        self.assertEqual(len(state.overview), 128)

    def test_old_frame_is_ignored(self):
        state = ConstellationState()
        state.ingest(message(2), now=1)
        state.ingest(message(1, ids=(3,)), now=2)
        self.assertEqual(state.last_received, 1)
        self.assertNotIn(3, state.histories)

    def test_invalid_message_atomic(self):
        state = ConstellationState()
        state.ingest(message())
        original = message(2)
        variants = []
        for mutate in (
            lambda m: m.update(version=99),
            lambda m: m.update(fft_size=64),
            lambda m: m["groups"][0].update(count=257),
            lambda m: m["groups"][0].update(id=99),
            lambda m: m["groups"][0].update(offset=2),
            lambda m: m["groups"][0].update(frame=999),
            lambda m: m.update(pilot_indices=[1]),
            lambda m: m["allocation"].update(power_linear=[0] * 16),
        ):
            meta = json.loads(original[1])
            mutate(meta)
            variants.append([original[0], json.dumps(meta).encode(), original[2]])
        variants.append([*original[:2], original[2][:-1]])
        records = np.frombuffer(original[2], dtype=SAMPLE_DTYPE).copy()
        records["power"][0] = float("nan")
        variants.append([*original[:2], records.tobytes()])
        for parts in variants:
            with self.assertRaises((ValueError, KeyError, TypeError)):
                state.ingest(parts)
            self.assertEqual(state.frame, 1)

    def test_cpp_wire_fixture(self):
        prefix = os.environ.get("CONSTELLATION_CPP_FIXTURE")
        if not prefix:
            self.skipTest("set CONSTELLATION_CPP_FIXTURE to the C++ test output prefix")
        parts = [Path(prefix + suffix).read_bytes() for suffix in (".iq", ".json", ".bin")]
        meta, _, groups = decode_message(parts)
        self.assertEqual(meta["session"], "123456")
        self.assertEqual(len(groups), 16)
        self.assertEqual(meta["frame"], 2)
        self.assertEqual(meta["allocation"]["frame"], 1)
        for group, samples in groups:
            self.assertEqual(group["plan_id"], 42)
            self.assertEqual(group["frame"], 1)
            self.assertEqual(len(samples), 256)
            np.testing.assert_array_equal(samples["subcarrier"], group["id"])
            np.testing.assert_array_equal(samples["power"], 4)


class ViewerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PyQt6 import QtWidgets
            from scripts.plot_const import ConstellationWindow
        except ImportError as exc:
            raise unittest.SkipTest(str(exc))
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.window_type = ConstellationWindow

    def setUp(self):
        self.save_patch = patch("scripts.qt_debug_plot_common.save_endpoint")
        self.save_patch.start()
        self.window = self.window_type("127.0.0.1", 12346, 50)
        self.window.timer.stop()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.save_patch.stop()

    def test_cards_toggle_restart_endpoint_clear(self):
        w = self.window
        w.handle_message(message(ids=range(1, 17)))
        self.assertEqual(len(w.cards), 16)
        self.assertFalse(w.normalize.isChecked())
        w.normalize.setChecked(True)
        np.testing.assert_array_equal(w.cards[1][3].getData()[0], 1)
        with patch("scripts.plot_const.time.monotonic", return_value=time.monotonic() + 5):
            w._refresh_status()
        self.assertIn("Frozen", w.cards[1][1].text())
        w.clear_history()
        self.assertFalse(w.cards)
        w.handle_message(message(2, ids=(1,)))
        self.assertEqual(len(w.cards), 1)
        w.endpoint_edit.setText("127.0.0.1:23456")
        w.connect_endpoint()
        self.assertFalse(w.cards)
        w.handle_message([np.ones(128, dtype="<c8").tobytes()])
        self.assertIn("Legacy", w.plan_label.text())

    def test_real_zmq_multipart_and_bad_frame(self):
        import zmq
        pub = zmq.Context.instance().socket(zmq.PUB)
        pub.setsockopt(zmq.LINGER, 0)
        port = pub.bind_to_random_port("tcp://127.0.0.1")
        self.window.endpoint_edit.setText(f"127.0.0.1:{port}")
        self.window.connect_endpoint()
        try:
            deadline = time.monotonic() + 3
            while not self.window.cards and time.monotonic() < deadline:
                pub.send_multipart(message())
                time.sleep(0.02)
                self.window.poll_socket()
            self.assertEqual(set(self.window.cards), {1, 2})
            pub.send_multipart([b"bad", b"bad", b"bad"])
            time.sleep(0.03)
            self.window.poll_socket()
            self.assertIn("Ignored invalid", self.window.status_label.text())
            self.assertEqual(len(self.window.state.histories[1].samples), 256)
        finally:
            pub.close()


if __name__ == "__main__":
    unittest.main()
