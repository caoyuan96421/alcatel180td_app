"""Main window: virtual front panel, manual adjustments, trend chart, log."""

from __future__ import annotations

import csv
import math
import time
from datetime import datetime

from PySide6.QtCharts import QChart, QChartView, QDateTimeAxis, QLineSeries, QLogValueAxis
from PySide6.QtCore import QDateTime, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from . import protocol as p
from .widgets import Lamp, LogBar
from .worker import MODE_LOCAL, MODE_REMOTE, SIMULATOR_PORT, DetectorWorker

MAX_POINTS = 7200
UNIT = "mbar·l/s"

STYLE = """
#panel { background: #23272c; border: 1px solid #0c0e10; border-radius: 8px; }
#panel QLabel { color: #aeb6bf; }
#display { background: #0b1410; border: 2px solid #050807; border-radius: 6px; }
#panel #readout { color: #5dff7a; }
#panel #readoutUnit, #panel #stateLabel { color: #3fbf58; }
#panel #faultBanner { background: #7a1f1a; color: #ffffff; border-radius: 5px; padding: 6px 8px; font-weight: bold; }
#panel QPushButton#faultClear { min-width: 50px; padding: 4px 8px; }
#panel #panelTitle { color: #e6e9ec; font-weight: bold; letter-spacing: 1px; }
#panel QPushButton {
    background: #3b4149; color: #f0f2f4; border: 1px solid #14171a;
    border-radius: 5px; padding: 8px 10px; font-weight: bold; min-width: 78px;
}
#panel QPushButton:hover { background: #48505a; }
#panel QPushButton:pressed, #panel QPushButton:checked { background: #1d6fb8; }
#panel QPushButton:disabled { background: #2d3136; color: #6c747d; }
#panel QPushButton#startKey { background: #1f7a3a; }
#panel QPushButton#startKey:hover { background: #269447; }
#panel QPushButton#stopKey { background: #a3302a; }
#panel QPushButton#stopKey:hover { background: #c13a33; }
#panel QPushButton#startKey:disabled, #panel QPushButton#stopKey:disabled { background: #2d3136; }
#panel QGroupBox { color: #aeb6bf; border: 1px solid #3a3f45; border-radius: 6px; margin-top: 10px; }
#panel QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; }
"""


def format_rate(value: float | None) -> str:
    if value is None:
        return "-.-E---"
    mantissa, exponent = f"{value:.1E}".split("E")
    return f"{mantissa}E{int(exponent):+03d}"


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Alcatel ASM 180 TD+ control")
        self.resize(1180, 760)
        self._worker: DetectorWorker | None = None
        self._last_status_time = 0.0
        self._state: p.State | None = None
        self._rate: float | None = None
        self._cycle_on: bool | None = None
        self._filament_on: bool | None = None
        self._message = ""
        self._mode = MODE_LOCAL
        self._csv_file = None
        self._csv_writer = None
        self._adjusting: str | None = None  # "peak" / "emission"

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.addLayout(self._build_connection_bar())
        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self._build_panel())
        splitter.addWidget(self._build_right_side())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter, 1)
        self.setStyleSheet(STYLE)

        self._watchdog = QTimer(self)
        self._watchdog.setInterval(500)
        self._watchdog.timeout.connect(self._check_link)
        self._watchdog.start()

        self._refresh_ports()
        self._mode_changed()
        self._reject_changed()
        self._set_connected(False)

    # ------------------------------------------------------------------ UI
    def _build_connection_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        self.port_combo = QComboBox()
        self.port_combo.setMinimumWidth(260)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self._refresh_ports)
        self.baud_combo = QComboBox()
        for baud in p.BAUD_RATES:
            self.baud_combo.addItem(str(baud), baud)
        self.baud_combo.setCurrentText(str(p.DEFAULT_BAUD))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Local — detector streams status", MODE_LOCAL)
        self.mode_combo.addItem("Remote — poll with Ctrl+F", MODE_REMOTE)
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        self.poll_label = QLabel("Poll every")
        self.poll_spin = QDoubleSpinBox()
        self.poll_spin.setRange(0.2, 60.0)
        self.poll_spin.setSingleStep(0.1)
        self.poll_spin.setValue(1.0)
        self.poll_spin.setSuffix(" s")
        self.poll_spin.valueChanged.connect(self._poll_interval_changed)
        self.connect_button = QPushButton("Connect")
        self.connect_button.clicked.connect(self._toggle_connection)
        self.link_label = QLabel("Disconnected")
        bar.addWidget(QLabel("Port"))
        bar.addWidget(self.port_combo)
        bar.addWidget(self.refresh_button)
        bar.addWidget(QLabel("Baud"))
        bar.addWidget(self.baud_combo)
        bar.addWidget(QLabel("Protocol"))
        bar.addWidget(self.mode_combo)
        bar.addWidget(self.poll_label)
        bar.addWidget(self.poll_spin)
        bar.addWidget(self.connect_button)
        bar.addSpacing(12)
        bar.addWidget(self.link_label, 1)
        return bar

    def _build_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setMinimumWidth(470)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        title = QLabel("HELIUM LEAK DETECTOR  ·  ASM 180 TD+")
        title.setObjectName("panelTitle")
        layout.addWidget(title)

        # Display
        display = QFrame()
        display.setObjectName("display")
        dlay = QVBoxLayout(display)
        dlay.setContentsMargins(14, 10, 14, 10)
        mono = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        self.state_label = QLabel("OFFLINE")
        self.state_label.setObjectName("stateLabel")
        state_font = QFont(mono)
        state_font.setPointSize(12)
        self.state_label.setFont(state_font)
        row = QHBoxLayout()
        self.readout = QLabel(format_rate(None))
        self.readout.setObjectName("readout")
        big = QFont(mono)
        big.setPointSize(40)
        big.setBold(True)
        self.readout.setFont(big)
        unit = QLabel(UNIT)
        unit.setObjectName("readoutUnit")
        unit.setFont(state_font)
        row.addWidget(self.readout)
        row.addWidget(unit, 0, Qt.AlignBottom)
        row.addStretch(1)
        self.bar = LogBar()
        dlay.addWidget(self.state_label)
        dlay.addLayout(row)
        dlay.addWidget(self.bar)
        layout.addWidget(display)

        fault_row = QHBoxLayout()
        self.fault_banner = QLabel()
        self.fault_banner.setObjectName("faultBanner")
        self.fault_banner.setWordWrap(True)
        self.fault_clear = QPushButton("Clear")
        self.fault_clear.setObjectName("faultClear")
        self.fault_clear.clicked.connect(self._clear_fault)
        fault_row.addWidget(self.fault_banner, 1)
        fault_row.addWidget(self.fault_clear)
        layout.addLayout(fault_row)
        self._clear_fault()

        # Lamps
        lamps = QGridLayout()
        self.lamp_cycle = Lamp("CYCLE")
        self.lamp_filament = Lamp("FILAMENT")
        self.lamp_rough = Lamp("ROUGHING", "#f2b632")
        self.lamp_gross = Lamp("GROSS LEAK", "#f2b632")
        self.lamp_fine = Lamp("FINE LEAK")
        self.lamp_reject = Lamp("REJECT", "#ff5a4d")
        self.lamp_sniff = Lamp("SNIFFING")
        self.lamp_fault = Lamp("FAULT", "#ff5a4d")
        self.lamp_link = Lamp("LINK", "#4aa3ff")
        for i, lamp in enumerate(
            (self.lamp_cycle, self.lamp_filament, self.lamp_rough, self.lamp_gross, self.lamp_fine,
             self.lamp_sniff, self.lamp_reject, self.lamp_fault, self.lamp_link)
        ):
            lamps.addWidget(lamp, i // 3, i % 3)
        layout.addLayout(lamps)

        # Reject level (app-side only)
        rej = QHBoxLayout()
        rej.addWidget(QLabel("Reject level (app only)"))
        self.reject_edit = QLineEdit("1.0E-08")
        self.reject_edit.setMaximumWidth(110)
        self.reject_edit.editingFinished.connect(self._reject_changed)
        rej.addWidget(self.reject_edit)
        rej.addWidget(QLabel(UNIT))
        rej.addStretch(1)
        layout.addLayout(rej)

        # Keys
        keys = QGroupBox("Cycle")
        kl = QGridLayout(keys)
        self.key_start = self._key("START\nTEST", lambda: self._send(p.START_TEST), "startKey")
        self.key_sniff = self._key("START\nSNIFF", lambda: self._send(p.START_SNIFF), "startKey")
        self.key_stop = self._key("STOP", lambda: self._send(p.STOP), "stopKey")
        self.key_autocal = self._key("AUTO\nCAL", self._autocal)
        self.key_gross_on = self._key("GROSS\nON", lambda: self._send(p.GROSS_ON))
        self.key_gross_off = self._key("GROSS\nOFF", lambda: self._send(p.GROSS_OFF))
        self.key_vent_on = self._key("VENT\nON", self._vent)
        self.key_vent_off = self._key("VENT\nOFF", lambda: self._send(p.VENT_OFF))
        self.key_filament = self._key("FILAMENT\nON / OFF", self._filament)
        self.key_clock = self._key("SET\nCLOCK", self._set_clock)
        for i, key in enumerate(
            (self.key_start, self.key_sniff, self.key_stop, self.key_autocal,
             self.key_gross_on, self.key_gross_off, self.key_vent_on, self.key_vent_off,
             self.key_filament, self.key_clock)
        ):
            kl.addWidget(key, i // 4, i % 4)
        layout.addWidget(keys)

        # Manual adjustments
        adj = QGroupBox("Manual adjustment")
        al = QGridLayout(adj)
        self.key_peak = self._key("HELIUM\nPEAK", None)
        self.key_emission = self._key("EMISSION\nCURRENT", None)
        for key in (self.key_peak, self.key_emission):
            key.setCheckable(True)
        self.key_peak.clicked.connect(lambda on: self._adjust("peak", on))
        self.key_emission.clicked.connect(lambda on: self._adjust("emission", on))
        self.key_minus = self._key("−", lambda: self._send(p.STEP_DOWN))
        self.key_plus = self._key("+", lambda: self._send(p.STEP_UP))
        for key in (self.key_minus, self.key_plus):
            key.setAutoRepeat(True)
            key.setAutoRepeatDelay(500)
            key.setAutoRepeatInterval(200)
        self.key_zero = self._key("RESTORE\nZERO", self._restore_zero)
        self.key_factory = self._key("FACTORY\nVALUES", self._factory_restore)
        self.adjust_label = QLabel("Select a parameter, then step it with − / +.")
        self.adjust_label.setWordWrap(True)
        al.addWidget(self.key_peak, 0, 0)
        al.addWidget(self.key_emission, 0, 1)
        al.addWidget(self.key_minus, 0, 2)
        al.addWidget(self.key_plus, 0, 3)
        al.addWidget(self.key_zero, 1, 0)
        al.addWidget(self.key_factory, 1, 1)
        al.addWidget(self.adjust_label, 1, 2, 1, 2)
        layout.addWidget(adj)
        layout.addStretch(1)

        self._keys = [
            self.key_start, self.key_sniff, self.key_stop, self.key_autocal, self.key_gross_on,
            self.key_gross_off, self.key_vent_on, self.key_vent_off, self.key_filament, self.key_clock,
            self.key_peak, self.key_emission, self.key_zero, self.key_factory,
        ]
        return panel

    def _key(self, text: str, slot, name: str | None = None) -> QPushButton:
        button = QPushButton(text)
        button.setMinimumHeight(52)
        if name:
            button.setObjectName(name)
        if slot is not None:
            button.clicked.connect(lambda _checked=False: slot())
        return button

    def _build_right_side(self) -> QWidget:
        side = QSplitter(Qt.Vertical)

        # Chart
        chart_box = QWidget()
        cl = QVBoxLayout(chart_box)
        cl.setContentsMargins(0, 0, 0, 0)
        self.series = QLineSeries()
        self.series.setPen(QPen(QColor("#2a78d6"), 2))
        self.chart = QChart()
        self.chart.addSeries(self.series)
        self.chart.legend().hide()
        self.chart.setMargins(self.chart.margins() * 0.4)
        self.axis_x = QDateTimeAxis()
        self.axis_x.setFormat("HH:mm:ss")
        self.axis_x.setTitleText("Time")
        self.axis_y = QLogValueAxis()
        self.axis_y.setBase(10)
        self.axis_y.setLabelFormat("%.0e")
        self.axis_y.setTitleText(f"Leak rate ({UNIT})")
        self.axis_y.setMinorTickCount(8)
        self.axis_y.setRange(1e-10, 1e-4)
        now = QDateTime.currentDateTime()
        self.axis_x.setRange(now, now.addSecs(60))
        self.chart.addAxis(self.axis_x, Qt.AlignBottom)
        self.chart.addAxis(self.axis_y, Qt.AlignLeft)
        self.series.attachAxis(self.axis_x)
        self.series.attachAxis(self.axis_y)
        view = QChartView(self.chart)
        view.setRenderHint(QPainter.Antialiasing)
        cl.addWidget(view, 1)
        buttons = QHBoxLayout()
        self.record_button = QPushButton("Record to CSV…")
        self.record_button.clicked.connect(self._toggle_recording)
        self.record_label = QLabel("Not recording")
        clear = QPushButton("Clear chart")
        clear.clicked.connect(self._clear_chart)
        buttons.addWidget(self.record_button)
        buttons.addWidget(self.record_label, 1)
        buttons.addWidget(clear)
        cl.addLayout(buttons)
        side.addWidget(chart_box)

        # Log + raw command line
        log_box = QWidget()
        ll = QVBoxLayout(log_box)
        ll.setContentsMargins(0, 0, 0, 0)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.log.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        ll.addWidget(self.log, 1)
        raw = QHBoxLayout()
        self.raw_edit = QLineEdit()
        self.raw_edit.setPlaceholderText("Raw command, e.g.  C   ^F   =DA 07 12 26\\r   (a single space lists commands)")
        self.raw_edit.returnPressed.connect(self._send_raw)
        self.raw_button = QPushButton("Send")
        self.raw_button.clicked.connect(self._send_raw)
        raw.addWidget(self.raw_edit, 1)
        raw.addWidget(self.raw_button)
        self.verbose_check = QCheckBox("Log every line")
        self.verbose_check.setToolTip("Status lines repeat constantly; by default one is logged only when its wording changes.")
        self.verbose_check.toggled.connect(self._verbose_changed)
        raw.addWidget(self.verbose_check)
        ll.addLayout(raw)
        side.addWidget(log_box)
        side.setStretchFactor(0, 3)
        side.setStretchFactor(1, 1)
        return side

    # ---------------------------------------------------------- connection
    def _refresh_ports(self) -> None:
        current = self.port_combo.currentText()
        self.port_combo.clear()
        try:
            from serial.tools import list_ports

            for info in sorted(list_ports.comports(), key=lambda i: i.device):
                label = info.device if not info.description or info.description == "n/a" else f"{info.device} — {info.description}"
                self.port_combo.addItem(label, info.device)
        except ImportError:
            self._log("!!", "pyserial is not installed; only the simulator is available.")
        self.port_combo.addItem(SIMULATOR_PORT, SIMULATOR_PORT)
        idx = self.port_combo.findText(current)
        if idx >= 0:
            self.port_combo.setCurrentIndex(idx)

    def _toggle_connection(self) -> None:
        if self._worker is not None:
            self._worker.stop()
            self.connect_button.setEnabled(False)
            return
        port = self.port_combo.currentData()
        if not port:
            return
        self._mode = self.mode_combo.currentData()
        worker = DetectorWorker(port, self.baud_combo.currentData(), self._mode, self.poll_spin.value(), self)
        worker.log_everything = self.verbose_check.isChecked()
        worker.opened.connect(self._on_opened)
        worker.closed.connect(self._on_closed)
        worker.update.connect(self._on_update)
        worker.traffic.connect(self._log)
        self._worker = worker
        self.connect_button.setEnabled(False)
        self.link_label.setText(f"Opening {port}…")
        worker.start()

    def _on_opened(self) -> None:
        self._last_status_time = time.monotonic()
        self._set_connected(True)
        if self._mode == MODE_LOCAL:
            self._log("--", "Port open; local protocol selected (L), waiting for the status stream.")
        else:
            self._log("--", "Port open; remote protocol selected (R), polling status with ^F.")

    def _on_closed(self, reason: str) -> None:
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.wait(2000)
            worker.deleteLater()
        self._set_connected(False)
        if reason:
            self._log("!!", reason)
            self.link_label.setText(reason)

    def _set_connected(self, connected: bool) -> None:
        self.connect_button.setEnabled(True)
        self.connect_button.setText("Disconnect" if connected else "Connect")
        for widget in (self.port_combo, self.baud_combo, self.refresh_button, self.mode_combo):
            widget.setEnabled(not connected)
        for key in self._keys:
            key.setEnabled(connected)
        self.raw_edit.setEnabled(connected)
        self.raw_button.setEnabled(connected)
        self.lamp_link.set_on(connected)
        if connected:
            self.link_label.setText("Connected")
        else:
            self.link_label.setText("Disconnected")
            self._adjusting = None
            self.key_peak.setChecked(False)
            self.key_emission.setChecked(False)
            self._state = self._rate = self._cycle_on = self._filament_on = None
            self._message = "OFFLINE"
            self._refresh_display()
        self._update_adjust_keys()

    def _poll_interval_changed(self, value: float) -> None:
        if self._worker is not None:
            self._worker.set_poll_interval(value)

    def _mode_changed(self) -> None:
        remote = self.mode_combo.currentData() == MODE_REMOTE
        self.poll_label.setVisible(remote)
        self.poll_spin.setVisible(remote)

    def _verbose_changed(self, on: bool) -> None:
        if self._worker is not None:
            self._worker.log_everything = on

    def _check_link(self) -> None:
        if self._worker is None or self.connect_button.text() != "Disconnect":
            return
        age = time.monotonic() - self._last_status_time
        limit = 5.0 if self._mode == MODE_LOCAL else 3 * self.poll_spin.value() + 2
        if age > limit:
            self.link_label.setText(f"Nothing received for {age:.0f} s — check cable (straight / null modem), baud rate, protocol")
            self.lamp_link.set_on(int(time.monotonic() * 2) % 2 == 0)
            self.state_label.setText("NO DATA")
        else:
            self.link_label.setText("Connected")
            self.lamp_link.set_on(True)

    # -------------------------------------------------------------- status
    def _on_update(self, update: p.Update) -> None:
        self._last_status_time = time.monotonic()
        if update.fault is not None:
            self._show_fault(update.fault)
            return
        if not update.recognized:
            # Unknown wording: show it as it came so nothing is hidden.
            self._message = update.raw
            self._refresh_display()
            return
        self._message = ""
        if update.cycle_on is not None:
            self._cycle_on = update.cycle_on
        if update.filament_on is not None:
            self._filament_on = update.filament_on
        if update.state is not None:
            self._state = update.state
            self._rate = update.leak_rate if update.state in p.TEST_STATES else None
        self._refresh_display()
        if update.leak_rate is not None and update.leak_rate > 0:
            self._add_point(update.leak_rate)
        if self._csv_writer is not None and update.state is not None:
            rate = "" if update.leak_rate is None else f"{update.leak_rate:.3E}"
            self._csv_writer.writerow([datetime.now().isoformat(timespec="milliseconds"), update.state.name, rate, update.raw])
            self._csv_file.flush()

    def _refresh_display(self) -> None:
        state, rate = self._state, self._rate
        self.readout.setText(format_rate(rate))
        self.bar.set_value(rate)
        if self._message:
            self.state_label.setText(self._message.upper()[:40])
        elif state is not None:
            self.state_label.setText(state.value.upper())
        else:
            self.state_label.setText("WAITING FOR DATA")
        self.lamp_cycle.set_on(bool(self._cycle_on))
        self.lamp_filament.set_on(bool(self._filament_on))
        self.lamp_rough.set_on(state in (p.State.ROUGHING, p.State.ROUGHING_OR_FIL_OFF))
        self.lamp_gross.set_on(state is p.State.GROSS)
        self.lamp_fine.set_on(state is p.State.FINE)
        self.lamp_sniff.set_on(state is p.State.SNIFF)
        reject = self._reject_level()
        self.lamp_reject.set_on(rate is not None and reject is not None and rate > reject)

    def _show_fault(self, fault: p.Fault) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.fault_banner.setText(f"FAULT {fault.code} · {fault.meaning}  ({fault.family}, {stamp})")
        self.fault_banner.setVisible(True)
        self.fault_clear.setVisible(True)
        self.lamp_fault.set_on(True)

    def _clear_fault(self) -> None:
        self.fault_banner.setVisible(False)
        self.fault_clear.setVisible(False)
        if hasattr(self, "lamp_fault"):
            self.lamp_fault.set_on(False)

    def _reject_level(self) -> float | None:
        try:
            value = float(self.reject_edit.text())
        except ValueError:
            return None
        return value if value > 0 else None

    def _reject_changed(self) -> None:
        level = self._reject_level()
        self.bar.set_reject(level)
        self.reject_edit.setStyleSheet("" if level is not None else "border: 1px solid #ff5a4d;")
        self._refresh_display()

    # --------------------------------------------------------------- chart
    def _add_point(self, rate: float) -> None:
        now = QDateTime.currentDateTime()
        self.series.append(now.toMSecsSinceEpoch(), rate)
        if self.series.count() > MAX_POINTS:
            self.series.removePoints(0, self.series.count() - MAX_POINTS)
        points = self.series.points()
        first = QDateTime.fromMSecsSinceEpoch(int(points[0].x()))
        self.axis_x.setRange(first, max(now, first.addSecs(60)))
        values = [pt.y() for pt in points]
        low = 10 ** math.floor(math.log10(min(values)))
        high = 10 ** math.ceil(math.log10(max(values)))
        if high <= low:
            high = low * 10
        self.axis_y.setRange(low, high)

    def _clear_chart(self) -> None:
        self.series.clear()

    def _toggle_recording(self) -> None:
        if self._csv_file is not None:
            self._csv_file.close()
            self._csv_file = self._csv_writer = None
            self.record_button.setText("Record to CSV…")
            self.record_label.setText("Not recording")
            return
        default = datetime.now().strftime("leak_%Y%m%d_%H%M%S.csv")
        path, _ = QFileDialog.getSaveFileName(self, "Record to CSV", default, "CSV files (*.csv)")
        if not path:
            return
        try:
            self._csv_file = open(path, "w", newline="", encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Record to CSV", f"Could not open the file:\n{exc}")
            return
        self._csv_writer = csv.writer(self._csv_file)
        self._csv_writer.writerow(["time", "state", "leak_rate_mbar_l_per_s", "raw"])
        self.record_button.setText("Stop recording")
        self.record_label.setText(f"Recording to {path}")

    # ------------------------------------------------------------ commands
    def _send(self, data: bytes) -> None:
        if self._worker is not None:
            self._worker.send(data)

    def _confirm(self, title: str, text: str) -> bool:
        answer = QMessageBox.question(self, title, text, QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        return answer == QMessageBox.Yes

    def _autocal(self) -> None:
        if self._confirm("Autocalibration", "Start an autocalibration cycle on the internal calibrated leak?"):
            self._send(p.AUTOCAL)

    def _vent(self) -> None:
        if self._confirm("Air vent", "Open the air vent? The detector inlet goes to atmosphere."):
            self._send(p.VENT_ON)

    def _filament(self) -> None:
        if self._confirm(
            "Filament",
            "Toggle the filament?\n\nThis command switches it to the other state. The FILAMENT lamp follows "
            "the detector's status stream in local protocol; in remote protocol the state is not reported.",
        ):
            self._send(p.FILAMENT_TOGGLE)

    def _set_clock(self) -> None:
        now = datetime.now()
        if self._confirm("Set clock", f"Set the detector's date and time to {now:%Y-%m-%d %H:%M:%S}?"):
            for command in p.clock_commands(datetime.now()):
                self._send(command)

    def _adjust(self, which: str, on: bool) -> None:
        commands = {
            "peak": (p.PEAK_ADJUST_ON, p.PEAK_ADJUST_OFF),
            "emission": (p.EMISSION_ADJUST_ON, p.EMISSION_ADJUST_OFF),
        }
        if self._adjusting and self._adjusting != which:
            self._send(commands[self._adjusting][1])  # leave the other mode first
        self._send(commands[which][0 if on else 1])
        self._adjusting = which if on else None
        self.key_peak.setChecked(self._adjusting == "peak")
        self.key_emission.setChecked(self._adjusting == "emission")
        self._update_adjust_keys()

    def _update_adjust_keys(self) -> None:
        active = self._adjusting is not None and self._worker is not None
        self.key_minus.setEnabled(active)
        self.key_plus.setEnabled(active)
        names = {"peak": "helium peak", "emission": "emission current"}
        if active:
            self.adjust_label.setText(
                f"Adjusting {names[self._adjusting]}. Step with − / + and watch the signal; "
                "press the key again to leave."
            )
        else:
            self.adjust_label.setText("Select a parameter, then step it with − / +.")

    def _restore_zero(self) -> None:
        if self._confirm("Restore zero", "Restore the zero value?"):
            self._send(p.ZERO_RESTORE)

    def _factory_restore(self) -> None:
        if self._confirm(
            "Factory values",
            "Restore the factory emission current and helium peak values?\n\n"
            "This discards the current manual adjustment.",
        ):
            self._send(p.FACTORY_RESTORE)

    def _send_raw(self) -> None:
        text = self.raw_edit.text()
        if not text:
            return
        self._send(p.decode_caret(text))
        self.raw_edit.clear()

    # ----------------------------------------------------------------- log
    def _log(self, direction: str, text: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        note = ""
        if direction == "RX":
            fault = p.parse_line(text).fault
            if fault is not None:
                note = f"   ← {fault.meaning} ({fault.family})"
        self.log.appendPlainText(f"{stamp} {direction}  {text}{note}")

    def closeEvent(self, event) -> None:
        if self._worker is not None:
            self._worker.closed.disconnect(self._on_closed)
            self._worker.stop()
            self._worker.wait(2000)
        if self._csv_file is not None:
            self._csv_file.close()
        super().closeEvent(event)
