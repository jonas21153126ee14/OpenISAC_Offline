from __future__ import annotations

import copy
import html
import time

import numpy as np
import pyqtgraph as pg
import zmq
from PyQt6 import QtCore, QtGui, QtWidgets

try:
    from constellation_stream import ConstellationState
    from constellation_reference import CONSTELLATION_POINTS
    from rx_gain_control import RxGainControl
    from qt_debug_plot_common import DebugPlotWindow, configure_plot, normalize_endpoint, parse_viewer_args
except ImportError:
    from scripts.constellation_stream import ConstellationState
    from scripts.constellation_reference import CONSTELLATION_POINTS
    from scripts.rx_gain_control import RxGainControl
    from scripts.qt_debug_plot_common import DebugPlotWindow, configure_plot, normalize_endpoint, parse_viewer_args

DEFAULT_PORT = 12346
STALE_SECONDS = 2.0
COLORS = ["#60a5fa", "#fb923c", "#4ade80", "#ff9f43", "#c084fc", "#facc15", "#f472b6",
          "#22d3ee", "#a3e635", "#2dd4bf", "#818cf8", "#fda4af", "#fdba74", "#e879f9", "#67e8f9", "#c4b5fd"]


def scatter_plot(title):
    plot = pg.PlotWidget()
    configure_plot(plot, title, "Imaginary (Q)", "Real (I)")
    for axis in ("left", "bottom"):
        plot.getAxis(axis).enableAutoSIPrefix(False)
    plot.setAspectLocked(True)
    plot.setMinimumHeight(280)
    return plot


def bin_ranges(values):
    values = sorted(set(int(v) for v in values))
    spans = []
    for value in values:
        if spans and value == spans[-1][1] + 1:
            spans[-1][1] = value
        else:
            spans.append([value, value])
    return ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in spans)


def reference_for(history, normalized, samples):
    points = CONSTELLATION_POINTS.get(history.name)
    if points is None or not len(samples):
        return np.empty(0, dtype=complex), "Reference unavailable"
    if normalized:
        return points, f"{len(points)} ideal locations (white +); received samples are colored"
    power = samples["power"]
    if np.allclose(power, power[0], rtol=1e-6, atol=0):
        return points * np.sqrt(float(power[0])), f"{len(points)} ideal locations at P={power[0]:.4g} (white +)"
    reference_power = float(np.median(power))
    return points * np.sqrt(reference_power), (
        f"White +: reference P={reference_power:.4g} (median configured power); Normalize for a shared scale")


def fit_points(plot, points, reference, all_points=False):
    x, y = points.getData()
    values = np.maximum(np.abs(x), np.abs(y)) if x is not None and len(x) else np.array([1.0])
    radius = float(np.max(values) if all_points else np.quantile(values, .995))
    rx, ry = reference.getData()
    if rx is not None and len(rx):
        radius = max(radius, float(np.max(np.maximum(np.abs(rx), np.abs(ry)))))
    radius = max(.1, radius) * 1.15
    plot.disableAutoRange()
    plot.setRange(xRange=(-radius, radius), yRange=(-radius, radius), padding=0)


class ConstellationDetail(QtWidgets.QDialog):
    """Resizable, live detail plot. The parent's Pause button freezes its data too."""
    def __init__(self, owner, cid):
        super().__init__(owner)
        self.owner, self.cid = owner, cid
        self.setWindowTitle(f"{owner.shown_histories()[cid].name} — detail")
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.WindowType.WindowMinMaxButtonsHint)
        self.resize(920, 900)
        layout = QtWidgets.QVBoxLayout(self)
        controls = QtWidgets.QHBoxLayout()
        controls.addWidget(QtWidgets.QLabel("FFT bin"))
        self.carrier = QtWidgets.QComboBox()
        self.carrier.addItem("All sampled bins", None)
        controls.addWidget(self.carrier, 1)
        for name, full in (("Fit 99.5%", False), ("Fit all", True)):
            button = QtWidgets.QPushButton(name)
            button.clicked.connect(lambda checked=False, full=full: fit_points(self.plot, self.points, self.reference, full))
            controls.addWidget(button)
        layout.addLayout(controls)
        self.label = QtWidgets.QLabel()
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.label)
        self.plot = scatter_plot("Received IQ")
        layout.addWidget(self.plot, 1)
        self.points = pg.ScatterPlotItem(size=owner.received_size.value(), pen=None, brush=owner._brushes[cid-1])
        self.reference = owner.make_reference()
        self.plot.addItem(self.points)
        self.plot.addItem(self.reference)
        self.carrier.currentIndexChanged.connect(lambda _: owner._render_detail(cid))
        self._bins = None
        self._initialized = False

    def closeEvent(self, event):
        self.owner.details.pop(self.cid, None)
        super().closeEvent(event)


class ConstellationWindow(DebugPlotWindow):
    def __init__(self, host: str, port: int, interval_ms: int) -> None:
        self.state = ConstellationState()
        self.cards = {}
        self.references = {}
        self.details = {}
        self._frozen_state = None
        self.connected_endpoint = None
        self._last_error = None
        self._allocation_key = None
        self._table_key = None
        self._brushes = []
        for color in COLORS:
            rgba = QtGui.QColor(color)
            rgba.setAlpha(180)
            self._brushes.append(pg.mkBrush(rgba))
        super().__init__(title="UE Power Control — Constellations", default_port=port,
                         host=host, interval_ms=interval_ms, multipart=True, conflate=False)
        _, control_host, _ = normalize_endpoint(self.endpoint_edit.text(), port)
        self.rx_gain_control = RxGainControl(control_host, parent=self)
        self.plot_layout.addWidget(self.rx_gain_control)
        toolbar = QtWidgets.QHBoxLayout()
        self.normalize = QtWidgets.QCheckBox("Normalize by √configured power")
        self.reference_toggle = QtWidgets.QCheckBox("Ideal reference (+)")
        self.reference_toggle.setChecked(True)
        self.pause_button = QtWidgets.QPushButton("Pause display")
        self.pause_button.setCheckable(True)
        self.fit_button = QtWidgets.QPushButton("Fit views")
        self.fit_button.setToolTip("Refit the axes after changing units or zoom. Display updates never reset your zoom.")
        self.clear_button = QtWidgets.QPushButton("Clear history")
        self.plan_label = QtWidgets.QLabel("Waiting for confirmed payload")
        toolbar.addWidget(self.normalize)
        toolbar.addWidget(self.reference_toggle)
        toolbar.addWidget(self.pause_button)
        toolbar.addWidget(self.fit_button)
        toolbar.addWidget(self.clear_button)
        toolbar.addStretch()
        self.plot_layout.addLayout(toolbar)
        options = QtWidgets.QHBoxLayout()
        self.received_size = QtWidgets.QSpinBox()
        self.received_size.setRange(1, 12)
        self.received_size.setValue(5)
        self.ideal_size = QtWidgets.QSpinBox()
        self.ideal_size.setRange(1, 12)
        self.ideal_size.setValue(3)
        for title, control in (("Received size", self.received_size), ("Ideal size", self.ideal_size)):
            options.addWidget(QtWidgets.QLabel(title))
            options.addWidget(control)
            control.valueChanged.connect(self._marker_sizes_changed)
        options.addWidget(self.plan_label, 1)
        self.plot_layout.addLayout(options)
        self.normalize.toggled.connect(self._render_all)
        self.reference_toggle.toggled.connect(self._render_all)
        self.pause_button.toggled.connect(self._pause_changed)
        self.fit_button.clicked.connect(self.fit_views)
        self.clear_button.clicked.connect(self.clear_history)
        self.tabs = QtWidgets.QTabWidget()
        self.plot_layout.addWidget(self.tabs)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        self.tabs.addTab(scroll, "Constellations")
        content = QtWidgets.QWidget()
        scroll.setWidget(content)
        layout = QtWidgets.QVBoxLayout(content)
        hint = QtWidgets.QLabel("Colored dots = received samples; white + = ideal positions, not received data. "
            "Newest samples overwrite oldest slots (4,096/type); plan changes keep points. Use Normalize to compare powers. Expand opens a larger view.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.card_grid = QtWidgets.QGridLayout()
        layout.addLayout(self.card_grid)
        self.empty_label = QtWidgets.QLabel("Waiting for classified payload. Idle/control IQ is available in the Subcarriers / overview tab.")
        self.empty_label.setWordWrap(True)
        layout.addWidget(self.empty_label)
        layout.addStretch()
        mapping = QtWidgets.QWidget()
        self.tabs.addTab(mapping, "Subcarriers / overview")
        mapping_layout = QtWidgets.QVBoxLayout(mapping)
        top = QtWidgets.QHBoxLayout()
        self.overview = scatter_plot("Unclassified overview — last OFDM symbol")
        self.overview.setFixedHeight(330)
        self.overview_points = pg.ScatterPlotItem(size=4, pen=None, brush=pg.mkBrush(148, 163, 184, 140))
        self.pilot_points = pg.ScatterPlotItem(size=8, symbol="x", pen=pg.mkPen("#fb923c"))
        self.overview.addItem(self.overview_points)
        self.overview.addItem(self.pilot_points)
        top.addWidget(self.overview)
        allocation_box = QtWidgets.QVBoxLayout()
        self.allocation_plot = pg.PlotWidget()
        configure_plot(self.allocation_plot, "Last confirmed payload allocation", "Constellation", "FFT bin")
        self.allocation_plot.setFixedHeight(190)
        self.allocation_plot.getAxis("left").setWidth(150)
        tick_font = QtGui.QFont(self.font())
        tick_font.setPointSize(8)
        self.allocation_plot.getAxis("left").setStyle(tickFont=tick_font)
        self.allocation_points = pg.ScatterPlotItem(size=5, pen=None, hoverable=True,
            tip=lambda x,y,data: f"FFT bin {data[0]} | {data[1]} | P={data[2]:.6g}")
        self.allocation_points.sigClicked.connect(self._allocation_clicked)
        self.allocation_plot.addItem(self.allocation_points)
        self.power_plot = pg.PlotWidget()
        configure_plot(self.power_plot, "Configured power", "Relative linear power", "FFT bin")
        self.power_plot.setFixedHeight(135)
        self.power_curve = self.power_plot.plot(pen=None, symbol="o", symbolSize=3, symbolBrush="#60a5fa")
        self.power_plot.setXLink(self.allocation_plot)
        allocation_box.addWidget(self.allocation_plot)
        allocation_box.addWidget(self.power_plot)
        top.addLayout(allocation_box)
        mapping_layout.addLayout(top)
        explanation = QtWidgets.QLabel("FFT bin is the UE's 0-based index (no fftshift). Signed k wraps bins >= N/2 to negative frequencies; bin 0 is DC. "
            "This table describes the last confirmed payload plan; retained constellations can belong to older plans. Click a point to select a bin.")
        explanation.setWordWrap(True)
        mapping_layout.addWidget(explanation)
        filters = QtWidgets.QHBoxLayout()
        self.type_filter = QtWidgets.QComboBox()
        self.type_filter.addItem("All constellations", None)
        self.bin_filter = QtWidgets.QSpinBox()
        self.bin_filter.setRange(-1, 65535)
        self.bin_filter.setValue(-1)
        self.bin_filter.setSpecialValueText("All bins")
        filters.addWidget(self.type_filter)
        filters.addWidget(QtWidgets.QLabel("FFT bin"))
        filters.addWidget(self.bin_filter)
        self.allocation_summary = QtWidgets.QLabel()
        self.allocation_summary.setWordWrap(True)
        filters.addWidget(self.allocation_summary, 1)
        mapping_layout.addLayout(filters)
        self.allocation_table = QtWidgets.QTableWidget(0, 4)
        self.allocation_table.setHorizontalHeaderLabels(["FFT bin (0-based)", "Signed k", "Constellation", "Power (linear)"])
        self.allocation_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.allocation_table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        mapping_layout.addWidget(self.allocation_table, 1)
        self.type_filter.currentIndexChanged.connect(self._render_table)
        self.bin_filter.valueChanged.connect(self._render_table)
        self.tabs.currentChanged.connect(self._render_table)

    def view_state(self):
        return self._frozen_state if self._frozen_state is not None else self.state

    def shown_histories(self):
        return self.view_state().histories

    def _marker_sizes_changed(self, *_):
        for cid, (_, _, _, points) in self.cards.items():
            points.setSize(self.received_size.value())
            self.references[cid].setSize(self.ideal_size.value())
        for dialog in self.details.values():
            dialog.points.setSize(self.received_size.value())
            dialog.reference.setSize(self.ideal_size.value())

    def _pause_changed(self, checked):
        self._frozen_state = copy.deepcopy(self.state) if checked else None
        self.pause_button.setText("Resume display" if checked else "Pause display")
        self._render_overview()
        self._render_all()

    def _reset_pause(self):
        self._frozen_state = None
        if hasattr(self, "pause_button"):
            with QtCore.QSignalBlocker(self.pause_button):
                self.pause_button.setChecked(False)
            self.pause_button.setText("Pause display")

    def connect_endpoint(self):
        try:
            endpoint, control_host, _ = normalize_endpoint(self.endpoint_edit.text(), self.default_port)
        except Exception:
            super().connect_endpoint()
            return
        changed = self.connected_endpoint is not None and endpoint != self.connected_endpoint
        super().connect_endpoint()
        self.connected_endpoint = endpoint
        if hasattr(self, "rx_gain_control") and changed:
            self.rx_gain_control.disconnect()
            self.rx_gain_control.host.setText(control_host)
        if changed:
            self._reset_pause()
            self.state.reset()
            self._drop_cards()
            self._clear_overview()
        self._last_error = None

    def _drop_cards(self):
        for dialog in list(self.details.values()):
            dialog.close()
            dialog.deleteLater()
        self.details.clear()
        for card, _, _, _ in self.cards.values():
            self.card_grid.removeWidget(card)
            card.deleteLater()
        self.cards.clear()
        self.references.clear()
        if hasattr(self, "empty_label"):
            self.empty_label.show()

    def _clear_overview(self):
        self._allocation_key = None
        self._table_key = None
        self.overview_points.setData([], [])
        self.pilot_points.setData([], [])
        self.allocation_points.setData([], [])
        self.power_curve.setData([], [])
        self.plan_label.setText("Waiting for confirmed payload")
        self.allocation_table.setRowCount(0)
        self.allocation_summary.clear()

    def clear_history(self):
        self._reset_pause()
        self.state.clear()
        self._drop_cards()
        self._render_overview()
        self._refresh_status()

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
                    self._reset_pause()
                    self._drop_cards()
                    self._clear_overview()
                    changed.clear()
                changed.update(updated)
                dirty = True
                self._last_error = None
            except (ValueError, KeyError, TypeError, OverflowError) as exc:
                self._last_error = f"Ignored invalid frame: {exc}"
        if dirty and self._frozen_state is None:
            self._render_overview()
            self._render_cards(changed)
        self._refresh_status()

    def handle_message(self, message):
        reset, changed = self.state.ingest([message] if isinstance(message, bytes) else message)
        if reset:
            self._reset_pause()
            self._drop_cards()
            self._clear_overview()
        if self._frozen_state is None:
            self._render_overview()
            self._render_cards(changed)
        self._refresh_status()

    def _render_overview(self):
        iq, meta = self.view_state().overview, self.view_state().meta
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
                    brush=[pg.mkBrush(COLORS[cid - 1]) for cid in ids],
                    data=[(k, meta["catalog"][str(cid)], p) for k,cid,p in zip(
                        meta["data_indices"], ids, allocation["power_linear"])])
                self.allocation_plot.getAxis("left").setTicks([
                    [(cid, meta["catalog"][str(cid)]) for cid in sorted(set(ids))]])
                self.power_curve.setData(meta["data_indices"], allocation["power_linear"])
                self._allocation_key = key
                selected = self.type_filter.currentData()
                with QtCore.QSignalBlocker(self.type_filter):
                    self.type_filter.clear()
                    self.type_filter.addItem("All constellations", None)
                    for cid in sorted(set(ids)):
                        self.type_filter.addItem(meta["catalog"][str(cid)], cid)
                    self.type_filter.setCurrentIndex(max(0, self.type_filter.findData(selected)))
                self.bin_filter.setMaximum(meta["fft_size"]-1)
                counts = {cid: ids.count(cid) for cid in sorted(set(ids))}
                self.allocation_summary.setText(" | ".join(
                    f"{meta['catalog'][str(cid)]}: {n} bins" for cid,n in counts.items()))
                self._table_key = None
        else:
            self._allocation_key = None
            self.allocation_points.setData([], [])
            self.power_curve.setData([], [])
            self._table_key = None
            self.allocation_table.setRowCount(0)
            self.allocation_summary.clear()
        if self.tabs.currentIndex() == 1:
            self._render_table()

    def _allocation_clicked(self, item, points, event):
        if points:
            self.type_filter.setCurrentIndex(0)
            self.bin_filter.setValue(int(points[0].data()[0]))

    def _render_table(self, *_):
        if self.tabs.currentIndex() != 1:
            return
        meta = self.view_state().meta
        allocation = meta["allocation"] if meta else None
        if not allocation:
            self.allocation_table.setRowCount(0)
            return
        cid_filter, bin_filter = self.type_filter.currentData(), self.bin_filter.value()
        key = (self._allocation_key, cid_filter, bin_filter)
        if key == self._table_key:
            return
        self._table_key = key
        rows = [(k,cid,p) for k,cid,p in zip(meta["data_indices"], allocation["constellation_ids"], allocation["power_linear"])
                if (cid_filter is None or cid == cid_filter) and (bin_filter < 0 or k == bin_filter)]
        self.allocation_table.setRowCount(len(rows))
        for row,(k,cid,power) in enumerate(sorted(rows)):
            signed = k if k < (meta["fft_size"]+1)//2 else k-meta["fft_size"]
            for col,value in enumerate((str(k), str(signed), meta["catalog"][str(cid)], f"{power:.9g}")):
                self.allocation_table.setItem(row, col, QtWidgets.QTableWidgetItem(value))

    def _render_all(self, *_):
        self._render_cards(set(self.shown_histories()))
        self._refresh_status()

    def make_reference(self):
        item = pg.ScatterPlotItem(size=self.ideal_size.value(), symbol="+",
            pen=pg.mkPen("#ffffff", width=1), brush=None)
        item.setZValue(2)  # Small white references remain visible within received clouds.
        return item

    def _draw(self, history, plot, points, reference, carrier=None):
        samples = history.samples
        if carrier is not None:
            samples = samples[samples["subcarrier"] == carrier]
        iq = samples["i"].astype(float) + 1j*samples["q"]
        normalized = self.normalize.isChecked()
        if normalized:
            iq /= np.sqrt(samples["power"].astype(float))
        points.setData(iq.real, iq.imag)
        ideal, note = reference_for(history, normalized, samples)
        if not self.reference_toggle.isChecked():
            ideal = np.empty(0, dtype=complex)
            note = "Ideal reference hidden"
        reference.setData(ideal.real, ideal.imag)
        mode = "normalized" if normalized else "equalized IQ"
        plot.setTitle(f"{html.escape(history.name)} — {mode}")
        return len(samples), note

    def open_detail(self, cid):
        if cid not in self.details:
            self.details[cid] = ConstellationDetail(self, cid)
        dialog = self.details[cid]
        dialog.show()
        self._render_detail(cid)
        dialog.raise_()

    def _render_detail(self, cid):
        dialog = self.details.get(cid)
        history = self.shown_histories().get(cid)
        if dialog is None or history is None:
            return
        bins = tuple(int(k) for k in np.unique(history.samples["subcarrier"]))
        if bins != dialog._bins:
            selected = dialog.carrier.currentData()
            with QtCore.QSignalBlocker(dialog.carrier):
                dialog.carrier.clear()
                dialog.carrier.addItem("All sampled bins", None)
                for k in bins:
                    dialog.carrier.addItem(str(k), k)
                dialog.carrier.setCurrentIndex(max(0, dialog.carrier.findData(selected)))
            dialog._bins = bins
        count, note = self._draw(history, dialog.plot, dialog.points, dialog.reference, dialog.carrier.currentData())
        carrier = dialog.carrier.currentData()
        selected = history.values(True)
        if carrier is not None:
            selected = selected[history.samples["subcarrier"] == carrier]
        rms = float(np.sqrt(np.mean(np.abs(selected)**2))) if len(selected) else 0.0
        centroid = complex(np.mean(selected)) if len(selected) else 0j
        source = "All sampled bins" if carrier is None else f"FFT bin {carrier}"
        dialog.sample_note = (f"{source}: {count:,} samples, RMS(IQ/√P)={rms:.3g}, "
            f"mean(IQ/√P)={centroid.real:+.3g}{centroid.imag:+.3g}j (raw samples; no recentering). {note}")
        self._refresh_detail_label(dialog, history)
        if not dialog._initialized:
            fit_points(dialog.plot, dialog.points, dialog.reference)
            dialog._initialized = True

    def _refresh_detail_label(self, dialog, history):
        dialog.label.setText(self._history_label(history, include_reference=False) + "\n" + dialog.sample_note)

    def fit_views(self):
        for cid,(_,_,plot,points) in self.cards.items():
            fit_points(plot, points, self.references[cid])
        for dialog in self.details.values():
            fit_points(dialog.plot, dialog.points, dialog.reference)

    def _render_cards(self, changed):
        for cid in sorted(changed):
            history = self.shown_histories()[cid]
            created = cid not in self.cards
            if cid not in self.cards:
                card = QtWidgets.QGroupBox(history.name)
                inner = QtWidgets.QVBoxLayout(card)
                label = QtWidgets.QLabel()
                label.setWordWrap(True)
                inner.addWidget(label)
                controls = QtWidgets.QHBoxLayout()
                expand = QtWidgets.QPushButton("Expand")
                expand.clicked.connect(lambda checked=False,cid=cid: self.open_detail(cid))
                fit = QtWidgets.QPushButton("Fit 99.5%")
                fit.setToolTip("Fit 99.5% of received samples. Outliers are retained; use the detail window's Fit all to include them.")
                fit.clicked.connect(lambda checked=False,cid=cid: fit_points(self.cards[cid][2], self.cards[cid][3], self.references[cid]))
                controls.addWidget(expand)
                controls.addWidget(fit)
                inner.addLayout(controls)
                plot = scatter_plot(history.name)
                plot.setFixedHeight(350)
                plot.setMinimumWidth(330)
                points = pg.ScatterPlotItem(size=self.received_size.value(), pen=None, brush=self._brushes[cid - 1])
                plot.addItem(points)
                self.references[cid] = self.make_reference()
                plot.addItem(self.references[cid])
                inner.addWidget(plot)
                self.cards[cid] = card, label, plot, points
                for pos, key in enumerate(sorted(self.cards)):
                    self.card_grid.addWidget(self.cards[key][0], pos // 3, pos % 3)
            _, _, plot, points = self.cards[cid]
            self._draw(history, plot, points, self.references[cid])
            if created:
                fit_points(plot, points, self.references[cid])
            self._render_detail(cid)
        self.empty_label.setVisible(not self.cards)

    def _history_label(self, history, include_reference=True):
        age = history.age(time.monotonic())
        when = time.strftime("%H:%M:%S", time.localtime(history.time_ns / 1e9))
        power = history.samples["power"]
        bins = np.unique(history.samples["subcarrier"])
        bin_text = bin_ranges(bins) if len(bins) <= 8 else f"{len(bins)} bins (hover for list)"
        normalized_rms = float(np.sqrt(np.mean(np.abs(history.values(True))**2)))
        plans = set(history.plan_ids)
        latest = history.plan_id if history.plan_id is not None else 'legacy QPSK'
        plan = f"Rolling {len(plans)} plans · latest {latest}" if len(plans)>1 else f"Plan {latest}"
        ideal_count = len(CONSTELLATION_POINTS.get(history.name, []))
        expected = f" · {ideal_count} ideal locations" if ideal_count else ""
        _, note = reference_for(history, self.normalize.isChecked(), history.samples)
        if not self.reference_toggle.isChecked():
            note = "Ideal reference hidden"
        return (f"{plan} · {len(power):,}/4,096 received samples{expected}\n"
            f"P {power.min():.4g}–{power.max():.4g} · FFT bins: {bin_text} · RMS(IQ/√P)={normalized_rms:.3g}\n"
            f"Last {when} ({age:.1f}s ago) · frame {history.frame}" + (" · Frozen" if age>STALE_SECONDS else "")
            + (f"\n{note}" if include_reference else ""))

    def _refresh_status(self):
        now = time.monotonic()
        if self.state.last_received is None:
            status = "Waiting for UE stream"
        else:
            age = now - self.state.last_received
            status = f"{'Stale / disconnected' if age > STALE_SECONDS else 'Receiving'} · last stream {age:.1f}s ago"
        if self._frozen_state is not None:
            status = "DISPLAY PAUSED · " + status
        self.status_label.setText(self._last_error or status)
        for cid, history in self.shown_histories().items():
            self.cards[cid][1].setText(self._history_label(history))
            plans = ", ".join(dict.fromkeys(history.plan_ids))
            self.cards[cid][1].setToolTip(f"Plans: {plans}\nSampled FFT bins: {bin_ranges(history.samples['subcarrier'])}\nSamples are not a count of unique transmitted symbols; not all ideal locations must occur.")
            if cid in self.details:
                self._refresh_detail_label(self.details[cid], history)
        meta = self.view_state().meta
        allocation = meta["allocation"] if meta else None
        if allocation:
            plan = allocation["plan_id"] if allocation["plan_id"] is not None else "legacy QPSK"
            age = max(0, meta["time_ns"] - allocation["time_ns"]) / 1e9
            age += now - self.view_state().last_received
            self.plan_label.setText(f"Last payload plan: {plan} · frame {allocation['frame']} · {age:.1f}s ago")
        else:
            self.plan_label.setText("Waiting for confirmed payload" if meta else "Legacy stream: allocation unavailable")

    def closeEvent(self, event):
        self.rx_gain_control.disconnect()
        for dialog in list(self.details.values()):
            dialog.close()
        super().closeEvent(event)


def main() -> None:
    args = parse_viewer_args("Plot UE Power Control constellations.", DEFAULT_PORT)
    app = QtWidgets.QApplication([])
    window = ConstellationWindow(args.host, args.port, args.interval_ms)
    window.resize(1380, 900)
    window.show()
    app.exec()


if __name__ == "__main__":
    main()
