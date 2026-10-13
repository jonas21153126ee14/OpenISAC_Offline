import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import sys
from pathlib import Path
import time
import unittest
from unittest.mock import patch
import zmq
from PyQt6 import QtWidgets
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.rx_gain_control import RxGainControl, REQUEST_PACKET_STRUCT, CTRL_HEADER


class GainControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_gain_command_units_readback_and_unsupported_backend(self):
        widget = RxGainControl("127.0.0.1")
        widget.timer.stop()
        with patch.object(widget, "_send", return_value=True) as send:
            widget.value.setValue(24.3)
            widget.apply_gain()
            self.assertEqual(REQUEST_PACKET_STRUCT.unpack(send.call_args.args[0]), (b"CMD ", b"RXGN", 243))
        class Socket:
            def __init__(self, mode, gain):
                self.packets = [REQUEST_PACKET_STRUCT.pack(CTRL_HEADER,b"RXGN",gain),
                                REQUEST_PACKET_STRUCT.pack(CTRL_HEADER,b"RXGA",mode)]
            def recv(self, flags):
                if self.packets: return self.packets.pop(0)
                raise zmq.Again()
            def close(self, *_): pass
        widget.socket = Socket(2, 240)  # Real device rounded/clamped request.
        widget.poll()
        self.assertEqual(widget.value.value(),24)
        self.assertIn("manual / AGC held",widget.status.text())
        widget.socket = Socket(-1,-2147483648)
        widget.poll()
        self.assertIn("no hardware",widget.status.text())
        widget.pending_since = time.monotonic()-3
        widget.poll()
        self.assertIn("No gain reply",widget.status.text())
        widget.disconnect()
        widget.deleteLater()

if __name__ == "__main__": unittest.main()
