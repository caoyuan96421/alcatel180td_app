"""A stand-in for the detector so the app can be tried without hardware.

It imitates the serial port interface used by the worker (write, read,
in_waiting, close). The pump-down curve is invented. Line formats follow the
two examples in the manual where it gives them; the roughing and sniffing
lines of the local protocol are guesses.
"""

from __future__ import annotations

import math
import random
import threading
import time

from . import protocol as p


class SimulatedDetector:
    STREAM_PERIOD = 0.5

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._out = bytearray()
        self._cycle_start: float | None = None
        self._sniff = False
        self._gross = False
        self._filament = True
        self._mode = "P"
        self._next_stream = 0.0
        self._line = bytearray()
        self.timeout = 0.05

    # --- serial port interface -------------------------------------------
    def _tick(self) -> None:
        if self._mode == "L" and time.monotonic() >= self._next_stream:
            self._next_stream = time.monotonic() + self.STREAM_PERIOD
            self._reply(self._stream_line())

    @property
    def in_waiting(self) -> int:
        self._tick()
        with self._lock:
            return len(self._out)

    def read(self, size: int = 1) -> bytes:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            self._tick()
            with self._lock:
                if self._out:
                    data = bytes(self._out[:size])
                    del self._out[:size]
                    return data
            time.sleep(0.005)
        return b""

    def write(self, data: bytes) -> int:
        for b in data:
            self._handle(bytes([b]))
        return len(data)

    def close(self) -> None:
        pass

    # --- behaviour ---------------------------------------------------------
    def _reply(self, text: str) -> None:
        with self._lock:
            self._out += text.encode("ascii") + b"\r"

    def _handle(self, ch: bytes) -> None:
        if self._line or ch == b"=":  # "=DA ..." / "=TI ..." lines
            if ch == b"\r":
                self._line.clear()
            else:
                self._line += ch
            return
        if ch in (p.PROTO_LOCAL, p.PROTO_REMOTE, p.PROTO_PRINTER):
            self._mode = ch.decode()
        elif ch == p.STATUS_REQUEST:
            self._reply(self._status())
        elif ch in (p.START_TEST, p.START_SNIFF):
            if not self._filament:
                self._reply("DEFAULT CODE: 209")
            else:
                self._cycle_start, self._sniff = time.monotonic(), ch == p.START_SNIFF
        elif ch in (p.STOP, p.VENT_ON):
            self._cycle_start = None
        elif ch == p.GROSS_ON:
            self._gross = True
        elif ch == p.GROSS_OFF:
            self._gross = False
        elif ch == p.FILAMENT_TOGGLE:
            self._filament = not self._filament
            if not self._filament:
                self._cycle_start = None
        elif ch == p.LIST_COMMANDS:
            self._reply("SIMULATOR: L R P C B S A U u V v T t Q q + - ^E ^F ^I ^Z")
        elif ch in b"ABCDEFLPQRSTUVqtuv+-\x09\x1a":
            pass
        else:
            self._reply("DEFAULT CODE: 101")

    def _phase(self) -> tuple[str, float | None]:
        """("idle" | "rough" | "FL" | "GL" | "LDS", leak rate)"""
        if self._cycle_start is None:
            return "idle", None
        t = time.monotonic() - self._cycle_start
        noise = 1 + random.uniform(-0.08, 0.08)
        if self._sniff:
            if t < 2:
                return "rough", None
            return "LDS", 5e-6 * noise * (1 + 0.5 * math.sin(t / 4))
        if t < 4:
            return "rough", None
        rate = (2e-9 + 5e-4 * math.exp(-(t - 4) / 3.0)) * noise
        return ("GL" if self._gross or rate > 1e-6 else "FL"), rate

    @staticmethod
    def _number(rate: float) -> str:
        mantissa, exponent = f"{rate:.1E}".split("E")
        return f"{mantissa} E{int(exponent)}"

    def _status(self) -> str:  # reply to Ctrl+F
        phase, rate = self._phase()
        if phase == "idle":
            return "A" if self._filament else "R"
        if phase == "rough":
            return "R"
        return f"{'TG' if phase == 'GL' else 'T'} {rate:.1E}"

    def _stream_line(self) -> str:  # local protocol
        phase, rate = self._phase()
        fil = "ON" if self._filament else "OFF"
        if phase == "idle":
            return f"CYCLE OFF / FILAMENT {fil}"
        if phase == "rough":
            return f"CYCLE ON / ROUGHING / FILAMENT {fil}"
        return f"{phase} TEST {self._number(rate)}"
