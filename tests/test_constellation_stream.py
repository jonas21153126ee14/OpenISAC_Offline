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
from scripts.constellation_reference import CONSTELLATION_POINTS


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
    def test_rolling_samples_keep_power_and_plan_provenance(self):
        state = ConstellationState()
        for frame in range(1, 25):
            parts = message(frame, ids=(4,), plan=frame, count=256)
            samples = np.frombuffer(parts[2], dtype=SAMPLE_DTYPE).copy()
            samples["power"] = frame*frame
            samples["i"], samples["q"] = frame, -frame
            parts[2] = samples.tobytes()
            state.ingest(parts)
        combined = state.histories[4]
        self.assertEqual(len(combined.samples), 4096)
        self.assertEqual(len(combined.plan_ids), 4096)
        self.assertEqual(set(combined.plan_ids), {str(i) for i in range(9,25)})
        np.testing.assert_array_equal(combined.values(True), 1-1j)
        state.ingest(parts)  # repeating the UE snapshot must not add samples
        self.assertEqual(len(combined.samples), 4096)
        state.clear()
        self.assertFalse(state.histories)
        state.ingest(parts)
        self.assertFalse(state.histories)
        state.ingest(message(1, ids=(1,), session="restarted"))
        self.assertEqual(set(state.histories), {1})

    def test_ring_overwrites_only_oldest_slots_in_place(self):
        state = ConstellationState()
        for frame in range(1, 17):
            state.ingest(message(frame, ids=(4,), plan=frame))
        history = state.histories[4]
        buffer_id = id(history._samples)
        original = history.samples.copy()
        # A partial batch replaces only that many slots, even across plans.
        parts = message(17, ids=(4,), plan=99, count=17)
        samples = np.frombuffer(parts[2], dtype=SAMPLE_DTYPE).copy()
        samples['i'] = 123
        parts[2] = samples.tobytes()
        state.ingest(parts)
        self.assertIs(history, state.histories[4])
        self.assertEqual(id(history._samples), buffer_id)
        self.assertEqual(len(history.samples), 4096)
        np.testing.assert_array_equal(history.samples[:17], samples)
        np.testing.assert_array_equal(history.samples[17:], original[17:])
        self.assertEqual(history.next_slot, 17)
        for frame in range(18, 34):
            state.ingest(message(frame, ids=(4,), count=256, plan=100))
        self.assertEqual(history.next_slot, 17)
        self.assertEqual(set(history.plan_ids), {'100'})

    def test_reference_geometry_matches_cpp_samples(self):
        prefix = os.environ.get("CONSTELLATION_CPP_FIXTURE")
        if not prefix:
            self.skipTest("set CONSTELLATION_CPP_FIXTURE for C++ geometry comparison")
        parts = [Path(prefix + suffix).read_bytes() for suffix in (".iq", ".json", ".bin")]
        meta, _, groups = decode_message(parts)
        for group, samples in groups:
            ideal = CONSTELLATION_POINTS[meta["catalog"][str(group["id"])]]
            received = (samples["i"]+1j*samples["q"])/np.sqrt(samples["power"])
            distances = np.abs(received[:,None] - ideal[None,:]).min(axis=1)
            self.assertLess(float(distances.max()), 2e-7)
            self.assertAlmostEqual(float(np.mean(np.abs(ideal)**2)), 1)
        self.assertEqual(len(CONSTELLATION_POINTS["256QAM"]), 256)
        _, counts = np.unique(np.round(np.abs(CONSTELLATION_POINTS["A-64APSK"]),8), return_counts=True)
        np.testing.assert_array_equal(counts, [16,48])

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

    def test_plan_change_keeps_existing_samples(self):
        state = ConstellationState()
        state.ingest(message())
        state.ingest(message(2, ids=(1,), plan=43))
        self.assertEqual(state.histories[1].plan_id, 43)
        self.assertEqual(len(state.histories[1].samples), 512)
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
        self.save_patch = patch(f"{self.window_type.__mro__[1].__module__}.save_endpoint")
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

    def test_zoom_survives_refresh_plan_and_normalization(self):
        w = self.window
        w.handle_message(message())
        plot = w.cards[1][2]
        plot.setRange(xRange=(.2,.4), yRange=(.3,.5), padding=0)
        before = np.array(plot.viewRange())
        w.handle_message(message(2))
        np.testing.assert_allclose(plot.viewRange(), before)
        w.normalize.setChecked(True)
        w.handle_message(message(3, plan=43))
        np.testing.assert_allclose(plot.viewRange(), before)

    def test_pause_holds_rendered_data_while_ingest_continues(self):
        w = self.window
        w.handle_message(message(1))
        before = w.cards[1][3].getData()[0].copy()
        w.pause_button.click()
        w.handle_message(message(2, plan=43))
        self.assertEqual(w.state.histories[1].plan_id, 43)
        self.assertEqual(w.view_state().histories[1].plan_id, 42)
        self.assertIn("DISPLAY PAUSED", w.status_label.text())
        np.testing.assert_array_equal(w.cards[1][3].getData()[0], before)
        self.assertIn("Plan 42", w.cards[1][1].text())
        w.pause_button.click()
        self.assertIn("latest 43", w.cards[1][1].text())
        w.pause_button.click()
        w.handle_message(message(1, session="restart"))
        self.assertFalse(w.pause_button.isChecked())

    def test_rolling_view_is_default_and_normalization_keeps_every_point(self):
        w = self.window
        for frame in (1,2,3):
            w.handle_message(message(frame, ids=(4,), plan=frame, count=3))
        self.assertEqual(len(w.cards[4][3].getData()[0]), 9)
        self.assertFalse(w.normalize.isChecked())
        w.normalize.setChecked(True)
        np.testing.assert_array_equal(w.cards[4][3].getData()[0], np.ones(9))
        self.assertIn("3 plans", w.cards[4][1].text())
        w.normalize.setChecked(False)
        self.assertEqual(len(w.cards[4][3].getData()[0]), 9)
        self.assertIn("latest 3", w.cards[4][1].text())

    def test_received_markers_are_larger_than_reference_and_adjustable(self):
        w = self.window
        w.handle_message(message(ids=(4,)))
        w.open_detail(4)
        self.assertGreater(w.received_size.value(), w.ideal_size.value())
        self.assertGreater(w.references[4].zValue(), w.cards[4][3].zValue())
        w.received_size.setValue(7)
        w.ideal_size.setValue(2)
        for item in (w.cards[4][3], w.details[4].points):
            self.assertEqual(item.opts['size'], 7)
        for item in (w.references[4], w.details[4].reference):
            self.assertEqual(item.opts['size'], 2)

    def test_subcarrier_table_filter_and_detail(self):
        w = self.window
        w.handle_message(message())
        w.tabs.setCurrentIndex(1)
        self.assertEqual(w.allocation_table.rowCount(), 16)
        w.type_filter.setCurrentIndex(w.type_filter.findData(2))
        self.assertEqual(w.allocation_table.rowCount(), 1)
        self.assertEqual(w.allocation_table.item(0,0).text(), "2")
        self.assertEqual(w.allocation_table.item(0,2).text(), "Type 2")
        self.assertEqual(w.allocation_table.item(0,3).text(), "4")
        w.type_filter.setCurrentIndex(0)
        w.bin_filter.setValue(16)
        self.assertEqual(w.allocation_table.item(0,1).text(), "-16")
        w.open_detail(1)
        dialog = w.details[1]
        dialog.carrier.setCurrentIndex(dialog.carrier.findData(1))
        self.assertEqual(len(dialog.points.getData()[0]), 256)
        dialog.plot.setRange(xRange=(.2,.4), yRange=(.3,.5), padding=0)
        before = dialog.plot.viewRange()
        w.handle_message(message(2))
        np.testing.assert_allclose(dialog.plot.viewRange(), before)
        with patch("scripts.plot_const.time.monotonic", return_value=time.monotonic() + 5):
            w._refresh_status()
        self.assertIn("Frozen", dialog.label.text())
        dialog.close()
        self.assertFalse(w.details)

    def test_reference_overlay_does_not_change_received_points(self):
        w = self.window
        parts = message(ids=(4,8))
        meta = json.loads(parts[1])
        meta["catalog"]["4"], meta["catalog"]["8"] = "256QAM", "A-64APSK"
        parts[1] = json.dumps(meta).encode()
        w.handle_message(parts)
        w.normalize.setChecked(True)
        for cid, count in ((4,256), (8,64)):
            self.assertEqual(len(w.references[cid].getData()[0]), count)
            np.testing.assert_array_equal(w.cards[cid][3].getData()[0], 1)
        w.reference_toggle.setChecked(False)
        self.assertEqual(len(w.references[4].getData()[0]), 0)
        self.assertIn("Ideal reference hidden", w.cards[4][1].text())
        np.testing.assert_array_equal(w.cards[4][3].getData()[0], 1)

    def test_every_type_has_white_reference_even_with_mixed_powers(self):
        w = self.window
        parts = message(ids=range(1,17))
        meta = json.loads(parts[1])
        meta['catalog'] = {str(i): name for i,name in enumerate(CONSTELLATION_POINTS,1)}
        parts[1] = json.dumps(meta).encode()
        records = np.frombuffer(parts[2],dtype=SAMPLE_DTYPE).copy()
        records['power'][::2] = 1.0
        parts[2] = records.tobytes()
        w.handle_message(parts)
        self.assertFalse(w.normalize.isChecked())
        for cid,name in enumerate(CONSTELLATION_POINTS,1):
            x,y = w.references[cid].getData()
            np.testing.assert_allclose(x+1j*y,CONSTELLATION_POINTS[name]*np.sqrt(2.5))
            self.assertIn('median configured power',w.cards[cid][1].text())
            self.assertEqual(w.references[cid].opts['pen'].color().name(),'#ffffff')
        w.normalize.setChecked(True)
        for cid,name in enumerate(CONSTELLATION_POINTS,1):
            x,y=w.references[cid].getData()
            np.testing.assert_allclose(x+1j*y,CONSTELLATION_POINTS[name])

    def test_collapsed_iq_is_reported_without_artificial_amplification(self):
        w = self.window
        parts = message(ids=(4,))
        meta = json.loads(parts[1]); meta['catalog']['4']='256QAM'
        parts[1] = json.dumps(meta).encode()
        records = np.frombuffer(parts[2],dtype=SAMPLE_DTYPE).copy()
        records['i'], records['q'] = .02, 0
        parts[2]=records.tobytes()
        w.handle_message(parts)
        np.testing.assert_allclose(w.cards[4][3].getData()[0],.02)
        self.assertIn('RMS(IQ/√P)=0.01',w.cards[4][1].text())
        self.assertIn('FFT bins: 4',w.cards[4][1].text())
        w.open_detail(4)
        w.details[4].carrier.setCurrentIndex(w.details[4].carrier.findData(4))
        self.assertIn('FFT bin 4: 256 samples, RMS(IQ/√P)=0.01',w.details[4].label.text())


if __name__ == "__main__":
    unittest.main()
