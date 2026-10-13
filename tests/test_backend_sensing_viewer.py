"""Qt and real ZeroMQ loopback checks; these do not exercise physical RF."""
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class BackendViewerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import backend_sensing_viewer as viewer
            import sensing_runtime_protocol as protocol
            from PyQt6 import QtWidgets
            import zmq
        except ImportError as exc:
            raise unittest.SkipTest(str(exc))
        cls.viewer, cls.protocol, cls.zmq = viewer, protocol, zmq
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.patches = [patch.object(self.viewer, name) for name in ("save_endpoint", "save_settings")]
        self.patches.append(patch.object(self.viewer.MainWindow, "_auto_load_latest_phase_calibration"))
        for p in self.patches:
            p.start()
        ctx = self.zmq.Context.instance()
        self.pub = ctx.socket(self.zmq.PUB)
        self.router = ctx.socket(self.zmq.ROUTER)
        port = self.pub.bind_to_random_port("tcp://127.0.0.1")
        control = self.router.bind_to_random_port("tcp://127.0.0.1")
        cfg = self.viewer.ViewerLaunchConfig("mono", port, control, 0, 1,
            "RD loopback test", True, 64, 32, 1)
        self.runtime = self.viewer.BackendViewerRuntime(cfg)
        self.window = self.viewer.MainWindow(self.runtime)
        self.window.timer.stop()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.pub.close(0)
        self.router.close(0)
        for p in reversed(self.patches):
            p.stop()

    def params_packet(self, aggregate=False):
        p = self.protocol
        flags = p.FLAG_BACKEND_SENSING_PROCESSING | p.FLAG_SENSING_METADATA_SIDECAR
        if aggregate:
            flags |= p.FLAG_AGGREGATED_STREAM
        return p.PARAMS_PACKET_STRUCT.pack(b"CTRL", b"PARM", 7, flags,
            p.FRAME_FORMAT_DENSE_RANGE_DOPPLER, 32, 64, 32, 64, 100, 64, 32,
            0, 0, 2 if aggregate else 1, 3 if aggregate else 1, 7500, 2, 2, 24000000, 30720, 0)

    def send_frame(self, frame_id, raw, aggregate=False):
        p = self.protocol
        peak = np.unravel_index(np.abs(np.fft.fftshift(raw, axes=0)).argmax(), raw.shape)
        points = np.asarray([peak], dtype="<i4").tobytes()
        metadata = p.SENSING_METADATA_HEADER_STRUCT.pack(b"SMD1",
            p.SENSING_METADATA_HEADER_STRUCT.size + len(points),
            0, 1, 0, 0, 0, 1, 1, 0, 0, 0, *([0.0] * 9), frame_id) + points
        data = raw.astype("<c8").tobytes()
        if aggregate:
            data = p.AGGREGATE_HEADER_STRUCT.pack(p.AGGREGATE_MAGIC_VERSION,
                2, len(data), 3, frame_id) + data + (raw*.5).astype('<c8').tobytes()
            metadata = p.AGGREGATE_METADATA_HEADER_STRUCT.pack(b"ASM1", 2, 3, 0, frame_id) + metadata + metadata
        self.pub.send_multipart([data, metadata])

    def receive_frame(self, frame_id, raw, aggregate=False):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            if self.router.poll(5):
                parts = self.router.recv_multipart()
                self.router.send_multipart([parts[0], self.params_packet(aggregate)])
            self.send_frame(frame_id, raw, aggregate)
            time.sleep(.02)
            self.app.processEvents()
            frame = self.runtime.get_channel(0).latest_frame
            if frame is not None and frame.frame_id == frame_id:
                self.window._refresh()
                return frame
        self.fail(f"No RD frame {frame_id}: {self.runtime.last_error()}")

    def test_window_and_target_window_fit_small_desktop(self):
        v = self.viewer
        desktop = v.QtCore.QRect(0, 0, 1366, 728)
        v.fit_window_to_screen(self.window, 1280, 820, desktop)
        v.fit_window_to_screen(self.window.targets_window, 720, 720, desktop)
        self.window.show()
        self.app.processEvents()
        for window in (self.window, self.window.targets_window):
            self.assertTrue(desktop.contains(window.frameGeometry()))
        self.assertGreater(self.window.control_scroll.verticalScrollBar().maximum(), 0)
        # Resizing remains possible; control contents cannot force window height.
        self.window.resize(900, 560)
        self.app.processEvents()
        self.assertEqual(self.window.height(), 560)

    def test_live_direct_rd_values_peak_overlay_and_staleness(self):
        raw = np.full((32, 64), 1e-6, dtype=np.complex64)
        raw[3, 7] = 2
        frame = self.receive_frame(42, raw)
        expected = 20*np.log10(np.abs(np.fft.fftshift(raw, axes=0)) + 1e-12)
        np.testing.assert_allclose(self.window.rd_img.image, expected)
        self.assertEqual(np.unravel_index(frame.rd.argmax(), frame.rd.shape), (19, 7))
        x, y = self.window.rd_cfar_marker.getData()
        np.testing.assert_array_equal(x, [3])
        np.testing.assert_array_equal(y, [7])
        center = self.window.rd_img.mapToParent(self.viewer.QtCore.QPointF(19.5, 7.5))
        self.assertAlmostEqual(center.x(), 3)
        self.assertAlmostEqual(center.y(), 7)
        self.assertIn("LIVE", self.window.lbl_status.toolTip())
        self.assertIsNone(self.window.md_img.image)
        # The next message really changes the image, even with no GUI restart.
        raw[3, 7], raw[5, 9] = 1e-6, 4
        self.receive_frame(43, raw)
        self.assertEqual(np.unravel_index(self.window.rd_img.image.argmax(), raw.shape), (21, 9))
        self.runtime.stop()
        self.runtime.get_channel(0).latest_frame.received_at = time.monotonic() - 3
        self.window._refresh()
        self.assertIn("STALE / retained", self.window.lbl_status.toolTip())
        self.assertIsNone(self.runtime.last_error())

    def test_live_aggregate_rd_pairs_original_frame_id(self):
        raw = np.full((32, 64), 1e-6, dtype=np.complex64)
        raw[-4, 11] = 3
        frame = self.receive_frame(123456, raw, aggregate=True)
        self.assertEqual(frame.frame_id, 123456)
        self.assertEqual(self.runtime.channel_count(), 2)
        other = self.runtime.get_channel(1).latest_frame
        self.assertEqual(other.frame_id, frame.frame_id)
        np.testing.assert_allclose(other.rd_complex, frame.rd_complex*.5)
        self.assertEqual(np.unravel_index(frame.rd.argmax(), frame.rd.shape), (12, 11))
        self.assertEqual(self.runtime.pending_bundle_count(), 0)
        self.assertIsNone(self.runtime.last_error())

    def test_cfar_commands_arrive_in_order_before_and_after_reconnect(self):
        expected = [self.protocol.build_control_command(command, value)
                    for command, value in ((b"CFMR", 0), (b"CFMP", -8000), (b"CFEN", 1))]
        for reconnect in (False, True):
            if reconnect:
                self.runtime.reconnect("127.0.0.1")
            # The GUI must enqueue commands without waiting for a socket poll.
            start = time.monotonic()
            for command, value in ((b"CFMR", 0), (b"CFMP", -8000), (b"CFEN", 1)):
                self.assertTrue(self.runtime.send_control_command(command, value))
            self.assertLess(time.monotonic() - start, 0.5)
            received = []
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and len(received) < len(expected):
                if self.router.poll(20):
                    parts = self.router.recv_multipart()
                    if parts[-1] in expected:
                        received.append(parts[-1])
                    self.router.send_multipart([parts[0], self.params_packet()])
                self.app.processEvents()
            self.assertEqual(received, expected)
        self.runtime.stop()
        self.assertFalse(self.runtime.send_control_command(b"CFEN", 0))

    def test_channel_iq_is_not_mislabeled_as_rd(self):
        p = self.protocol.ViewerRuntimeParams(version=7)
        self.runtime._set_viewer_params(p)
        with self.assertRaisesRegex(ValueError, "not dense range-doppler"):
            self.runtime._build_display_frame(ch_id=0, frame_id=1,
                raw_frame=np.ones((32, 64), dtype=np.complex64), metadata=None, viewer_params=p)
        self.window._refresh()
        self.assertIn("No RD", self.window.lbl_status.toolTip())
        self.assertIsNone(self.window.rd_img.image)

    def test_micro_doppler_range_controls_do_not_overwrite_each_other(self):
        with patch.object(self.runtime, "send_control_command", return_value=True) as send:
            self.window.txt_range_bin.setText("7")
            self.window._set_range_bin()
            self.assertEqual(self.window.txt_md_range.text(), "7")
            send.assert_called_with(b"MDRB", 7)
            # Applying CFAR settings must not restore the other field's old 0.
            send.reset_mock()
            self.window._apply_backend_settings()
            send.assert_called_with(b"MDRB", 7)
            self.window.txt_md_range.setText("11")
            self.window._apply_backend_settings()
            self.assertEqual(self.window.txt_range_bin.text(), "11")
            self.assertEqual(send.call_args_list[-1].args, (b"MDRB", 11))

    def test_energy_changes_do_not_change_colors_until_user_requests_fit(self):
        v,p = self.viewer,self.protocol
        params = p.parse_params_packet(self.params_packet())
        self.runtime._set_viewer_params(params)
        raw = np.full((32,64),1e-4,dtype=np.complex64)
        md = np.full((8,8),-60,dtype=np.float32)
        def display(frame_id, amplitude):
            raw[3,7] = amplitude
            md[2,3] = 20*np.log10(amplitude)
            frame = self.runtime._build_display_frame(ch_id=0,frame_id=frame_id,
                raw_frame=raw,metadata=SimpleNamespace(md_spectrum=md.copy()),viewer_params=params)
            self.runtime.get_channel(0).latest_frame=frame
            self.window._refresh()
        display(100,.1)
        rd_levels = self.window.rd_img.getLevels().copy()
        md_levels = self.window.md_img.getLevels().copy()
        background = self.window.rd_img.image[0,0]
        display(101,100)
        np.testing.assert_array_equal(self.window.rd_img.getLevels(),rd_levels)
        np.testing.assert_array_equal(self.window.md_img.getLevels(),md_levels)
        self.assertEqual(self.window.rd_img.image[0,0],background)
        self.window.fit_colors_button.click()
        fitted_rd = self.window.rd_img.getLevels().copy()
        fitted_md = self.window.md_img.getLevels().copy()
        self.assertFalse(np.array_equal(rd_levels,fitted_rd))
        display(102,.0001)
        np.testing.assert_array_equal(self.window.rd_img.getLevels(),fitted_rd)
        np.testing.assert_array_equal(self.window.md_img.getLevels(),fitted_md)
        low,high=self.window.color_level_inputs['rd']
        low.setValue(-100); high.setValue(-20)
        self.window._apply_color_levels()
        np.testing.assert_array_equal(self.window.rd_img.getLevels(),[-100,-20])
        low.setValue(-10)  # Invalid bounds leave the current scale intact.
        self.window._apply_color_levels()
        np.testing.assert_array_equal(self.window.rd_img.getLevels(),[-100,-20])

    def test_first_positive_md_spectrum_is_not_all_red_and_then_stays_fixed(self):
        params = self.protocol.parse_params_packet(self.params_packet())
        self.runtime._set_viewer_params(params)
        raw = np.full((32,64), 1e-4, dtype=np.complex64)
        md = np.linspace(10, 50, 64, dtype=np.float32).reshape(8,8)
        for frame_id, data in ((1, md), (2, md + 90)):
            frame = self.runtime._build_display_frame(ch_id=0, frame_id=frame_id,
                raw_frame=raw, metadata=SimpleNamespace(md_spectrum=data), viewer_params=params)
            self.runtime.get_channel(0).latest_frame = frame
            self.window._refresh()
            if frame_id == 1:
                levels = self.window.md_img.getLevels().copy()
                self.assertGreater(levels[1], md.max())
                np.testing.assert_array_equal(self.window.md_img.image, md)
            else:
                np.testing.assert_array_equal(self.window.md_img.getLevels(), levels)
                self.assertIn("above color maximum", self.window.md_scale_status.text())

    def test_md_warmup_refits_automatic_scale_but_preserves_manual_scale(self):
        params = self.protocol.parse_params_packet(self.params_packet())
        self.runtime._set_viewer_params(params)
        raw = np.full((32,64), 1e-4, dtype=np.complex64)
        def display(frame_id, md):
            frame = self.runtime._build_display_frame(ch_id=0, frame_id=frame_id,
                raw_frame=raw, metadata=SimpleNamespace(md_spectrum=md), viewer_params=params)
            self.runtime.get_channel(0).latest_frame = frame
            self.window._refresh()
        display(1, np.full((8,8), -40, dtype=np.float32))
        original = self.window.md_img.getLevels().copy()
        display(2, np.empty((0,0), dtype=np.float32))
        display(3, np.full((8,8), 30, dtype=np.float32))
        self.assertFalse(np.array_equal(original, self.window.md_img.getLevels()))
        self.window._apply_color_levels()
        manual = self.window.md_img.getLevels().copy()
        display(4, np.empty((0,0), dtype=np.float32))
        display(5, np.full((8,8), -80, dtype=np.float32))
        np.testing.assert_array_equal(manual, self.window.md_img.getLevels())
if __name__ == "__main__":
    unittest.main()
