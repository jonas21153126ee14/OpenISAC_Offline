from __future__ import annotations

import html
import time

import numpy as np
import pyqtgraph as pg
import zmq
from PyQt6 import QtGui, QtWidgets

try:
    from constellation_stream import ConstellationState
    from qt_debug_plot_common import DebugPlotWindow, configure_plot, normalize_endpoint, parse_viewer_args
except ImportError:
    from scripts.constellation_stream import ConstellationState
    from scripts.qt_debug_plot_common import DebugPlotWindow, configure_plot, normalize_endpoint, parse_viewer_args

DEFAULT_PORT = 12346
STALE_SECONDS = 2.0
COLORS = ["#60a5fa", "#fb923c", "#4ade80", "#f87171", "#c084fc", "#facc15", "#f472b6",
          "#22d3ee", "#a3e635", "#2dd4bf", "#818cf8", "#fda4af", "#fdba74", "#e879f9", "#67e8f9", "#c4b5fd"]


def scatter_plot(title):
    plot = pg.PlotWidget()
    configure_plot(plot, title, "Imaginary (Q)", "Real (I)")
    for axis in ("left", "bottom"):
        plot.getAxis(axis).enableAutoSIPrefix(False)
    plot.setAspectLocked(True)
    plot.setMinimumHeight(280)
    return plot


class ConstellationWindow(DebugPlotWindow):
    def __init__(self, host: str, port: int, interval_ms: int) -> None:
        self.state = ConstellationState()
        self.cards = {}
        self.connected_endpoint = None
        self._last_error = None
        self._allocation_key = None
        self._brushes = [pg.mkBrush(color) for color in COLORS]
        super().__init__(title="UE Power Control — Constellations", default_port=port,
                         host=host, interval_ms=interval_ms, multipart=True, conflate=False)
        toolbar = QtWidgets.QHBoxLayout()
        self.normalize = QtWidgets.QCheckBox("Normalize by √configured power")
        self.clear_button = QtWidgets.QPushButton("Clear history")
        self.plan_label = QtWidgets.QLabel("Waiting for confirmed payload")
        toolbar.addWidget(self.normalize)
        toolbar.addWidget(self.clear_button)
        toolbar.addWidget(self.plan_label, 1)
        self.plot_layout.addLayout(toolbar)
        self.normalize.toggled.connect(self._render_all)
        self.clear_button.clicked.connect(self.clear_history)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        self.plot_layout.addWidget(scroll)
        content = QtWidgets.QWidget()
        scroll.setWidget(content)
        layout = QtWidgets.QVBoxLayout(content)
        top = QtWidgets.QHBoxLayout()
        self.overview = scatter_plot("Unclassified overview — last OFDM symbol")
        self.overview.setFixedHeight(390)
        self.overview_points = pg.ScatterPlotItem(size=4, pen=None, brush=pg.mkBrush(148, 163, 184, 140))
        self.pilot_points = pg.ScatterPlotItem(size=8, symbol="x", pen=pg.mkPen("#fb923c"))
        self.overview.addItem(self.overview_points)
        self.overview.addItem(self.pilot_points)
        top.addWidget(self.overview)
        allocation_box = QtWidgets.QVBoxLayout()
        self.allocation_plot = pg.PlotWidget()
        configure_plot(self.allocation_plot, "Last confirmed payload allocation", "Constellation", "FFT bin")
        self.allocation_plot.setFixedHeight(245)
        self.allocation_plot.getAxis("left").setWidth(150)
        tick_font = QtGui.QFont(self.font())
        tick_font.setPointSize(8)
        self.allocation_plot.getAxis("left").setStyle(tickFont=tick_font)
        self.allocation_points = pg.ScatterPlotItem(size=5, pen=None)
        self.allocation_plot.addItem(self.allocation_points)
        self.power_plot = pg.PlotWidget()
        configure_plot(self.power_plot, "Configured power", "Relative linear power", "FFT bin")
        self.power_plot.setFixedHeight(140)
        self.power_curve = self.power_plot.plot(pen=None, symbol="o", symbolSize=3, symbolBrush="#60a5fa")
        self.power_plot.setXLink(self.allocation_plot)
        allocation_box.addWidget(self.allocation_plot)
        allocation_box.addWidget(self.power_plot)
        top.addLayout(allocation_box)
        layout.addLayout(top)
        self.card_grid = QtWidgets.QGridLayout()
        layout.addLayout(self.card_grid)
        layout.addStretch()

    def connect_endpoint(self):
        try:
            endpoint, _, _ = normalize_endpoint(self.endpoint_edit.text(), self.default_port)
        except Exception:
            super().connect_endpoint()
            return
        changed = self.connected_endpoint is not None and endpoint != self.connected_endpoint
        super().connect_endpoint()
        self.connected_endpoint = endpoint
        if changed:
            self.state.reset()
            self._drop_cards()
            self._clear_overview()
        self._last_error = None

    def _drop_cards(self):
        for card, _, _, _ in self.cards.values():
            self.card_grid.removeWidget(card)
            card.deleteLater()
        self.cards.clear()

    def _clear_overview(self):
        self._allocation_key = None
        self.overview_points.setData([], [])
        self.pilot_points.setData([], [])
        self.allocation_points.setData([], [])
        self.power_curve.setData([], [])
        self.plan_label.setText("Waiting for confirmed payload")

    def clear_history(self):
        self.state.clear()
        self._drop_cards()

    def poll_socket(self):
        if self.sock is None:
            return
        # Bounded work per tick; ingest every complete message, redraw just once.
        dirty, changed = False, set()
        for _ in range(32):
            try:
                parts = self.sock.recv_multipart(flags=zmq.NOBLOCK)
            except zmq.Again:
                break
            except Exception as exc:
                self._last_error = f"Receive error: {exc}"
                break
            try:
                reset, updated = self.state.ingest(parts)
                if reset:
                    self._drop_cards()
                    self._clear_overview()
                    changed.clear()
                changed.update(updated)
                dirty = True
                self._last_error = None
            except (ValueError, KeyError, TypeError, OverflowError) as exc:
                self._last_error = f"Ignored invalid frame: {exc}"
        if dirty:
            self._render_overview()
            self._render_cards(changed)
        self._refresh_status()

    def handle_message(self, message):
        reset, changed = self.state.ingest([message] if isinstance(message, bytes) else message)
        if reset:
            self._drop_cards()
            self._clear_overview()
        self._render_overview()
        self._render_cards(changed)
        self._refresh_status()

    def _render_overview(self):
        iq, meta = self.state.overview, self.state.meta
        if meta:
            values, pilot_values = iq[meta["data_indices"]], iq[meta["pilot_indices"]]
            self.overview.setTitle("Unclassified overview — last OFDM symbol")
        else:
            # Old streams have no resource metadata. Do not guess FFT/pilot layout.
            values, pilot_values = iq, np.empty(0, dtype=complex)
            self.overview.setTitle("Legacy IQ overview — labels unavailable")
        good = np.isfinite(values)
        self.overview_points.setData(values.real[good], values.imag[good])
        good = np.isfinite(pilot_values)
        self.pilot_points.setData(pilot_values.real[good], pilot_values.imag[good])
        allocation = meta["allocation"] if meta else None
        if allocation:
            ids = allocation["constellation_ids"]
            key = (allocation["plan_id"], tuple(meta["data_indices"]), tuple(ids), tuple(allocation["power_linear"]))
            if key != self._allocation_key:
                self.allocation_points.setData(meta["data_indices"], ids,
                    brush=[self._brushes[cid - 1] for cid in ids])
                self.allocation_plot.getAxis("left").setTicks([
                    [(cid, meta["catalog"][str(cid)]) for cid in sorted(set(ids))]])
                self.power_curve.setData(meta["data_indices"], allocation["power_linear"])
                self._allocation_key = key
        else:
            self._allocation_key = None
            self.allocation_points.setData([], [])
            self.power_curve.setData([], [])

    def _render_all(self, *_):
        self._render_cards(set(self.state.histories))

    def _render_cards(self, changed):
        for cid in sorted(changed):
            history = self.state.histories[cid]
            if cid not in self.cards:
                card = QtWidgets.QGroupBox(history.name)
                inner = QtWidgets.QVBoxLayout(card)
                label = QtWidgets.QLabel()
                label.setWordWrap(True)
                inner.addWidget(label)
                plot = scatter_plot(history.name)
                plot.setFixedHeight(280)
                plot.setMinimumWidth(330)
                points = pg.ScatterPlotItem(size=4, pen=None, brush=self._brushes[cid - 1])
                plot.addItem(points)
                inner.addWidget(plot)
                self.cards[cid] = card, label, plot, points
                for pos, key in enumerate(sorted(self.cards)):
                    self.card_grid.addWidget(self.cards[key][0], pos // 3, pos % 3)
            _, _, plot, points = self.cards[cid]
            iq = history.values(self.normalize.isChecked())
            points.setData(iq.real, iq.imag)
            scale = "normalized" if self.normalize.isChecked() else "equalized IQ"
            plot.setTitle(f"{html.escape(history.name)} — {scale}")
            radius = max(0.1, float(np.max(np.maximum(np.abs(iq.real), np.abs(iq.imag)))) * 1.12)
            plot.setRange(xRange=(-radius, radius), yRange=(-radius, radius), padding=0)

    def _refresh_status(self):
        now = time.monotonic()
        if self.state.last_received is None:
            status = "Waiting for UE stream"
        else:
            age = now - self.state.last_received
            status = f"{'Stale / disconnected' if age > STALE_SECONDS else 'Receiving'} · last stream {age:.1f}s ago"
        self.status_label.setText(self._last_error or status)
        for cid, history in self.state.histories.items():
            age = history.age(now)
            when = time.strftime("%H:%M:%S", time.localtime(history.time_ns / 1e9))
            power = history.samples["power"]
            plan = history.plan_id if history.plan_id is not None else "legacy QPSK"
            self.cards[cid][1].setText(
                f"Plan {plan} · {len(power):,} points · P {power.min():.4g}–{power.max():.4g}\n"
                f"Last {when} ({age:.1f}s ago) · frame {history.frame}"
                + (" · Frozen" if age > STALE_SECONDS else ""))
        meta = self.state.meta
        allocation = meta["allocation"] if meta else None
        if allocation:
            plan = allocation["plan_id"] if allocation["plan_id"] is not None else "legacy QPSK"
            age = max(0, meta["time_ns"] - allocation["time_ns"]) / 1e9
            age += now - self.state.last_received
            self.plan_label.setText(f"Last payload plan: {plan} · frame {allocation['frame']} · {age:.1f}s ago")
        else:
            self.plan_label.setText("Waiting for confirmed payload" if meta else "Legacy stream: allocation unavailable")


def main() -> None:
    args = parse_viewer_args("Plot UE Power Control constellations.", DEFAULT_PORT)
    app = QtWidgets.QApplication([])
    window = ConstellationWindow(args.host, args.port, args.interval_ms)
    window.resize(1380, 900)
    window.show()
    app.exec()


if __name__ == "__main__":
    main()
