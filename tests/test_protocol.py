from datetime import datetime

import pytest

from alcatel180td import protocol as p


@pytest.mark.parametrize(
    "line,state,rate",
    [
        ("A", p.State.IDLE, None),
        ("R", p.State.ROUGHING_OR_FIL_OFF, None),
        ("T 1.2E-08", p.State.FINE, 1.2e-8),
        ("T1.2 E-8", p.State.FINE, 1.2e-8),
        ("TG 3.4E-05", p.State.GROSS, 3.4e-5),
        ("  TG 3.4 E -5 ", p.State.GROSS, 3.4e-5),
        ("FL TEST 1.2 E-8", p.State.FINE, 1.2e-8),
        ("GL TEST 5.0E-4", p.State.GROSS, 5.0e-4),
        ("LDS TEST 5.0 E-6", p.State.SNIFF, 5.0e-6),
    ],
)
def test_parse_state(line, state, rate):
    update = p.parse_line(line)
    assert update.recognized and update.state is state
    if rate is None:
        assert update.leak_rate is None
    else:
        assert update.leak_rate == pytest.approx(rate)


def test_parse_local_stream_flags():
    update = p.parse_line("CYCLE OFF / FILAMENT ON")
    assert (update.cycle_on, update.filament_on, update.state) == (False, True, p.State.IDLE)
    update = p.parse_line("CYCLE ON / FILAMENT OFF")
    assert (update.cycle_on, update.filament_on, update.state) == (True, False, None)


@pytest.mark.parametrize("line", ["", "T", "TG", "13 NOV. 1996", "10.49:06", "TEST", "AUTO MODE /FL"])
def test_unknown_lines_are_not_recognized(line):
    assert not p.parse_line(line).recognized


@pytest.mark.parametrize(
    "line,code,word",
    [
        ("DEFAULT CODE: 200", "200", "Spectro"),
        ("DEFAULT CODE : 209", "209", "Filament"),
        ("default code 303", "303", "pump"),
        ("101", "101", "Unknown"),
    ],
)
def test_fault_decoding(line, code, word):
    fault = p.parse_line(line).fault
    assert fault.code == code and word in fault.meaning


def test_unlisted_fault_code_still_reports_family():
    fault = p.parse_line("DEFAULT CODE: 207").fault
    assert fault.code == "207" and fault.family == "Spectrometer" and "not listed" in fault.meaning


def test_clock_commands():
    assert p.clock_commands(datetime(2026, 12, 7, 16, 5, 9)) == [b"=DA 07 12 26\r", b"=TI 16 05 09\r"]


def test_caret_round_trip():
    assert p.decode_caret("^F") == b"\x06" == p.STATUS_REQUEST
    assert p.decode_caret("^e^I^Z") == b"\x05\x09\x1a"
    assert p.decode_caret("=DA 01 02 03\\r") == b"=DA 01 02 03\r"
    assert p.decode_caret("^^") == b"^"
    assert p.printable(b"\x06C\r") == "^FC\\r"
    assert p.printable(b" ") == "<space>"


def test_simulator_cycle():
    from alcatel180td.simulator import SimulatedDetector

    sim = SimulatedDetector()
    sim.write(p.PROTO_REMOTE + p.STATUS_REQUEST)
    assert sim.read(10) == b"A\r"
    sim.write(p.START_TEST + p.STATUS_REQUEST)
    assert sim.read(10) == b"R\r"
    sim.write(p.STOP + p.STATUS_REQUEST)
    assert sim.read(10) == b"A\r"


def test_simulator_local_stream_and_fault():
    from alcatel180td.simulator import SimulatedDetector

    sim = SimulatedDetector()
    sim.write(p.PROTO_LOCAL)
    assert sim.read(100) == b"CYCLE OFF / FILAMENT ON\r"
    sim.write(p.FILAMENT_TOGGLE + p.START_TEST)
    assert p.parse_line(sim.read(100).decode()).fault.code == "209"
