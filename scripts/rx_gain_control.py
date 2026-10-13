"""UE RX gain control with backend readback; no implicit gain on connect."""
from __future__ import annotations

import os
import time
from uuid import uuid4
import zmq
from PyQt6 import QtCore, QtWidgets

try:
    from sensing_runtime_protocol import (CTRL_HEADER, REQ_HEADER, REQUEST_PACKET_STRUCT,
        build_control_command, make_control_dealer, make_tcp_endpoint)
except ImportError:
    from scripts.sensing_runtime_protocol import (CTRL_HEADER, REQ_HEADER, REQUEST_PACKET_STRUCT,
        build_control_command, make_control_dealer, make_tcp_endpoint)


class RxGainControl(QtWidgets.QGroupBox):
    def __init__(self, host, port=10001, parent=None):
        super().__init__("UE RX gain", parent)
        self.socket = None
        self.pending_since = None
        self.gain = None
        self.mode = None
        self.host = QtWidgets.QLineEdit(host)
        self.port = QtWidgets.QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(port)
        self.value = QtWidgets.QDoubleSpinBox()
        self.value.setRange(-100, 100)
        self.value.setDecimals(1)
        self.value.setSuffix(" dB")
        self.value.setToolTip("Set pauses UE AGC/search gain. Backend clamps to the device range.")
        self.set_button = QtWidgets.QPushButton("Set RX gain")
        self.refresh_button = QtWidgets.QPushButton("Read gain")
        self.resume_button = QtWidgets.QPushButton("Restore configured AGC")
        self.status = QtWidgets.QLabel("Not queried")
        self.status.setWordWrap(True)
        self.host.setMaximumWidth(180)
        layout = QtWidgets.QHBoxLayout(self)
        for item in (QtWidgets.QLabel("Host"), self.host, QtWidgets.QLabel("Control port"),
                     self.port, self.value, self.set_button, self.refresh_button, self.resume_button, self.status):
            layout.addWidget(item)
        self.set_button.clicked.connect(self.apply_gain)
        self.refresh_button.clicked.connect(self.request_status)
        self.resume_button.clicked.connect(self.resume)
        self.host.editingFinished.connect(self.disconnect)
        self.port.valueChanged.connect(self.disconnect)
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(50)

    def disconnect(self, *_):
        if self.socket is not None:
            self.socket.close(0)
        self.socket = None
        self.pending_since = None
        self.gain = self.mode = None
        self.status.setText("Not queried")

    def _send(self, packet):
        try:
            if self.socket is None:
                self.socket = make_control_dealer(make_tcp_endpoint(self.host.text(), self.port.value()),
                    identity=f"rx-gain-{os.getpid()}-{uuid4().hex[:8]}")
            self.socket.send(packet, flags=zmq.NOBLOCK)
            return True
        except (zmq.ZMQError, ValueError) as error:
            self.status.setText(f"Send failed: {error}")
            return False

    def apply_gain(self):
        if self._send(build_control_command(b"RXGN", int(round(self.value.value()*10)))):
            self.status.setText("Requested; waiting for backend readback")
            QtCore.QTimer.singleShot(150, self.request_status)

    def resume(self):
        if self._send(build_control_command(b"RXGA", 1)):
            QtCore.QTimer.singleShot(150, self.request_status)

    def request_status(self):
        self.gain = self.mode = None
        if self._send(REQUEST_PACKET_STRUCT.pack(REQ_HEADER, b"RXGN", 0)) and self._send(
                REQUEST_PACKET_STRUCT.pack(REQ_HEADER, b"RXGA", 0)):
            self.pending_since = time.monotonic()

    def poll(self):
        if self.socket is None:
            return
        for _ in range(16):
            try:
                payload = self.socket.recv(flags=zmq.NOBLOCK)
            except zmq.Again:
                break
            except zmq.ZMQError as error:
                self.disconnect()
                self.status.setText(f"Receive failed: {error}")
                return
            if len(payload) != REQUEST_PACKET_STRUCT.size:
                continue
            header, command, value = REQUEST_PACKET_STRUCT.unpack(payload)
            if header != CTRL_HEADER:
                continue
            if command == b"RXGN": self.gain = value
            if command == b"RXGA": self.mode = value
        if self.gain is not None and self.mode is not None:
            self.pending_since = None
            if self.mode == -1:
                self.status.setText("Backend has no hardware RX gain (simulation)")
            elif self.mode == -2:
                self.status.setText("RX gain update failed; check UE log")
            else:
                mode = {0: "fixed", 1: "AGC", 2: "manual / AGC held"}.get(self.mode, "unknown")
                self.status.setText(f"Readback: {self.gain/10:.1f} dB · {mode}")
                self.value.setValue(self.gain/10)
            self.gain = self.mode = None
        elif self.pending_since is not None and time.monotonic()-self.pending_since > 2:
            self.pending_since = None
            self.status.setText("No gain reply; check UE control port / rebuild UE")
