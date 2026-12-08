"""RS232 protocol of the Alcatel ASM 180 TD / TD+ / ASM 181 TD+ leak detector.

Source: user's manual ref. 104435, section B 30 ("Controlling the detector
with a micro-computer"). The detector takes single ASCII characters as
commands. This module has no Qt or serial dependency so it can be tested alone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

DEFAULT_BAUD = 9600
BAUD_RATES = (110, 150, 300, 1200, 1800, 2400, 4800, 9600)  # DIP switch S6

# Protocol selection
PROTO_PRINTER = b"P"  # factory default: tickets only
PROTO_LOCAL = b"L"  # continuous status stream
PROTO_REMOTE = b"R"  # replies only when asked

# Commands
LIST_COMMANDS = b" "
START_TEST = b"C"
START_SNIFF = b"B"
STOP = b"S"
AUTOCAL = b"A"
GROSS_ON, GROSS_OFF = b"U", b"u"
VENT_ON, VENT_OFF = b"V", b"v"
PEAK_ADJUST_ON, PEAK_ADJUST_OFF = b"T", b"t"
EMISSION_ADJUST_ON, EMISSION_ADJUST_OFF = b"Q", b"q"
STEP_UP, STEP_DOWN = b"+", b"-"
FILAMENT_TOGGLE = b"\x05"  # Ctrl+E
STATUS_REQUEST = b"\x06"  # Ctrl+F
FACTORY_RESTORE = b"\x09"  # Ctrl+I: factory emission and helium peak values
ZERO_RESTORE = b"\x1a"  # Ctrl+Z
LANG_ENGLISH, LANG_FRENCH, LANG_GERMAN = b"E", b"F", b"D"

# Default (fault) codes: first digit is the family.
ERROR_FAMILIES = {
    "0": "Initialisation",
    "1": "RS232 command",
    "2": "Spectrometer",
    "3": "Pumping system",
}
ERROR_CODES = {
    "011": "RAM test defect",
    "012": "Real time clock defect",
    "013": "EPROM checksum defect",
    "100": "RS232 time out expired",
    "101": "Unknown RS232 command",
    "102": "Incomplete RS232 command line",
    "103": "Invalid RS232 character",
    "200": "Spectro parameter unit",
    "201": "Incompatible reference leak value",
    "202": "Background level too high",
    "204": "Helium peak adjustment defect",
    "205": "Emission current adjustment limit exceeded",
    "206": "Calibration interrupted",
    "208": "Electronic zero init",
    "209": "Filament emission defect",
    "210": "Triode (spectro) pressure safety activated",
    "211": "Amplifier zero adjustment init",
    "301": "Exhaust pressure above 10 mbar",
    "302": "Turbomolecular pump in acceleration mode",
    "303": "Turbomolecular pump defect",
    "304": "LDS (sniffer) flow too high",
    "305": "LDS (sniffer) probe clogged",
}


@dataclass(frozen=True)
class Fault:
    code: str
    meaning: str
    family: str

    def __str__(self) -> str:
        return f"{self.code}  {self.meaning}"


def describe_code(code: str) -> Fault:
    code = code.zfill(3)
    family = ERROR_FAMILIES.get(code[0], "Unknown family")
    return Fault(code, ERROR_CODES.get(code, f"Code not listed in the manual ({family.lower()} family)"), family)


class State(Enum):
    IDLE = "Not in cycle"
    ROUGHING = "Roughing"
    ROUGHING_OR_FIL_OFF = "Roughing / filament off"
    FINE = "Fine leak test"
    GROSS = "Gross leak test"
    SNIFF = "Sniffing (LDS) test"


TEST_STATES = (State.FINE, State.GROSS, State.SNIFF)


@dataclass(frozen=True)
class Update:
    """What one received line told us. Fields that the line says nothing about are None."""

    raw: str
    state: State | None = None
    leak_rate: float | None = None  # mbar.l/s (unit as printed on the tickets)
    cycle_on: bool | None = None
    filament_on: bool | None = None
    fault: Fault | None = None

    @property
    def recognized(self) -> bool:
        return (self.state, self.cycle_on, self.filament_on, self.fault) != (None, None, None, None)


_NUM = r"(\d+(?:\.\d*)?\s*E\s*[+-]?\s*\d+)"
# Reply to Ctrl+F in remote protocol: "A", "R", "T <value>" or "TG <value>".
_REPLY = re.compile(rf"(TG|T|A|R)\s*{_NUM}?", re.IGNORECASE)
_REPLY_STATES = {"A": State.IDLE, "R": State.ROUGHING_OR_FIL_OFF, "T": State.FINE, "TG": State.GROSS}
# Lines streamed in local protocol. The manual shows two:
#   "CYCLE OFF / FILAMENT ON"   and   "FL TEST 1.2 E-8"
_TEST = re.compile(rf"\b(FL|GL|LDS)\b\s*(?:TEST)?\s*:?\s*{_NUM}", re.IGNORECASE)
_CYCLE = re.compile(r"\bCYCLE\s+(ON|OFF)\b", re.IGNORECASE)
_FILAMENT = re.compile(r"\bFIL(?:AMENT)?\.?\s+(ON|OFF)\b", re.IGNORECASE)
_ROUGHING = re.compile(r"\bROUGH", re.IGNORECASE)
_TEST_STATES = {"FL": State.FINE, "GL": State.GROSS, "LDS": State.SNIFF}
# Fault report, e.g. the printer ticket line "DEFAULT CODE: 200".
_FAULT = re.compile(r"\b(?:DEFAULT|DEFAUT|FAULT|ERROR|FEHLER)\b[^0-9]*(\d{1,3})\b", re.IGNORECASE)


def _to_float(text: str | None) -> float | None:
    if not text:
        return None
    try:
        return float(re.sub(r"\s+", "", text))
    except ValueError:
        return None


def parse_line(line: str) -> Update:
    """Interpret one received line (any protocol). Unknown lines come back unrecognized."""
    text = line.strip()
    m = _REPLY.fullmatch(text)
    if m:
        state = _REPLY_STATES[m.group(1).upper()]
        value = _to_float(m.group(2))
        if state in TEST_STATES and value is None:
            return Update(text)
        if state not in TEST_STATES:
            # "R" can also mean filament off outside a cycle, so it says nothing about the cycle.
            return Update(text, state=state, cycle_on=False if state is State.IDLE else None)
        return Update(text, state=state, leak_rate=value, cycle_on=True)

    m = _FAULT.search(text)
    if m:
        return Update(text, fault=describe_code(m.group(1)))
    if re.fullmatch(r"\d{3}", text) and text in ERROR_CODES:
        return Update(text, fault=describe_code(text))

    fields: dict = {}
    m = _CYCLE.search(text)
    if m:
        fields["cycle_on"] = m.group(1).upper() == "ON"
        if not fields["cycle_on"]:
            fields["state"] = State.IDLE
    m = _FILAMENT.search(text)
    if m:
        fields["filament_on"] = m.group(1).upper() == "ON"
    m = _TEST.search(text)
    if m:
        value = _to_float(m.group(2))
        if value is not None:
            fields.update(state=_TEST_STATES[m.group(1).upper()], leak_rate=value, cycle_on=True)
    elif _ROUGHING.search(text):
        fields.update(state=State.ROUGHING, cycle_on=True)
    return Update(text, **fields)


def clock_commands(now: datetime) -> list[bytes]:
    """Commands that set the detector's date and time."""
    return [
        now.strftime("=DA %d %m %y\r").encode("ascii"),
        now.strftime("=TI %H %M %S\r").encode("ascii"),
    ]


def decode_caret(text: str) -> bytes:
    """Turn typed text into bytes: ^F is Ctrl+F, \\r is CR, ^^ is a caret."""
    out = bytearray()
    i = 0
    while i < len(text):
        ch = text[i]
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if ch == "^" and nxt == "^":
            out.append(ord("^"))
            i += 2
        elif ch == "^" and nxt.isalpha():
            out.append(ord(nxt.upper()) - 64)
            i += 2
        elif ch == "\\" and nxt == "r":
            out.append(13)
            i += 2
        elif ch == "\\" and nxt == "n":
            out.append(10)
            i += 2
        else:
            out += ch.encode("latin-1", errors="replace")
            i += 1
    return bytes(out)


def printable(data: bytes) -> str:
    """Show bytes with control characters in caret notation."""
    parts = []
    for b in data:
        if b == 13:
            parts.append("\\r")
        elif b == 10:
            parts.append("\\n")
        elif b < 32:
            parts.append("^" + chr(b + 64))
        elif b == ord("^"):
            parts.append("^^")
        elif b == 32 and len(data) == 1:
            parts.append("<space>")
        else:
            parts.append(chr(b))
    return "".join(parts)
