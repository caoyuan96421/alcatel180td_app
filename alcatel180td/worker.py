"""Background thread that owns the serial port."""

from __future__ import annotations

import queue
import re
import time

from PySide6.QtCore import QThread, Signal

from . import protocol as p

SIMULATOR_PORT = "Simulator (no hardware)"
MODE_LOCAL = "local"  # detector streams its status; nothing to poll
MODE_REMOTE = "remote"  # detector answers Ctrl+F status requests


class DetectorWorker(QThread):
    opened = Signal()
    closed = Signal(str)  # reason; empty when the user disconnected
    update = Signal(object)  # protocol.Update, one per received line
    traffic = Signal(str, str)  # "TX" / "RX", text

    def __init__(self, port: str, baud: int, mode: str = MODE_LOCAL, poll_interval: float = 1.0, parent=None):
        super().__init__(parent)
        self._port = port
        self._baud = baud
        self._mode = mode
        self._poll_interval = poll_interval
        self._queue: queue.Queue[bytes] = queue.Queue()
        self._running = True
        self._last_signature = ""
        self.log_everything = False

    # --- called from the GUI thread ---------------------------------------
    def send(self, data: bytes) -> None:
        self._queue.put(data)

    def set_poll_interval(self, seconds: float) -> None:
        self._poll_interval = max(0.2, seconds)

    def stop(self) -> None:
        self._running = False

    # --- thread -------------------------------------------------------------
    def _open(self):
        if self._port == SIMULATOR_PORT:
            from .simulator import SimulatedDetector

            return SimulatedDetector()
        import serial

        return serial.Serial(
            self._port,
            self._baud,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.05,
            write_timeout=1.0,
        )

    def run(self) -> None:
        try:
            port = self._open()
        except Exception as exc:  # serial.SerialException, OSError, ImportError
            self.closed.emit(f"Could not open {self._port}: {exc}")
            return
        self.opened.emit()
        reason = ""
        buffer = bytearray()
        next_poll = time.monotonic() + 0.3
        try:
            self._write(port, p.PROTO_LOCAL if self._mode == MODE_LOCAL else p.PROTO_REMOTE)
            while self._running:
                try:
                    while True:
                        self._write(port, self._queue.get_nowait())
                except queue.Empty:
                    pass
                now = time.monotonic()
                if self._mode == MODE_REMOTE and now >= next_poll:
                    port.write(p.STATUS_REQUEST)
                    if self.log_everything:
                        self.traffic.emit("TX", p.printable(p.STATUS_REQUEST))
                    next_poll = now + self._poll_interval
                chunk = port.read(port.in_waiting or 1)
                if chunk:
                    buffer += chunk
                    self._split_lines(buffer)
        except Exception as exc:
            reason = f"Connection lost: {exc}"
        finally:
            try:
                port.close()
            except Exception:
                pass
        self.closed.emit(reason)

    def _write(self, port, data: bytes) -> None:
        port.write(data)
        self.traffic.emit("TX", p.printable(data))

    def _split_lines(self, buffer: bytearray) -> None:
        while True:
            idx = min((i for i in (buffer.find(b"\r"), buffer.find(b"\n")) if i >= 0), default=-1)
            if idx < 0:
                if len(buffer) > 4096:  # no terminator at all: flush
                    idx = len(buffer)
                else:
                    return
            line = bytes(buffer[:idx]).decode("latin-1").strip()
            del buffer[: idx + 1]
            if not line:
                continue
            parsed = p.parse_line(line)
            self.update.emit(parsed)
            # Status lines repeat endlessly; log one only when its wording changes
            # (digits ignored), unless the user asked for everything.
            signature = re.sub(r"[0-9.+-]+", "#", line)
            routine = parsed.recognized and parsed.fault is None and signature == self._last_signature
            if parsed.fault is None:
                self._last_signature = signature
            if self.log_everything or not routine:
                self.traffic.emit("RX", line)
