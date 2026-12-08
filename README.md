# Alcatel ASM 180 TD+ control panel

A PySide6 desktop app that controls an Alcatel ASM 180 TD / TD+ / ASM 181 TD+
helium leak detector over its rear RS232 port.

![Screenshot](docs/screenshot.png)

- **Virtual front panel**: leak rate readout, logarithmic bargraph, state lamps
  (cycle, filament, roughing, gross leak, fine leak, sniffing, reject, fault),
  and keys for start test, start sniff, stop, autocalibration, gross leak
  on/off, air vent on/off, filament and clock.
- **Manual adjustment**: helium peak and emission current with − / + stepping
  (the keys auto-repeat while held), restore zero, restore factory values.
- **Local (streaming) protocol by default**: the detector sends its status
  continuously, so nothing is polled. Remote protocol (poll with Ctrl+F) is
  available from the Protocol box.
- **Fault decoding**: default codes are translated to their meaning and family
  in a banner on the panel and in the log.
- Leak rate trend chart (log scale), CSV recording, traffic log, raw command
  line, and a built-in simulator for trying the app without the instrument.

## Install and run

```
pip install .
alcatel180td
```

or, without installing: `pip install PySide6 pyserial` then `python -m alcatel180td`.

Pick the serial port (or "Simulator (no hardware)"), then Connect.

## Wiring and serial settings

- 9-pin Sub-D on the detector; 9600 baud, 8 data bits, no parity, 1 stop bit
  by default. The baud rate is set by DIP switch S6 on the main board.
- No hardware handshaking is used.
- If nothing is received, try the other cable type (straight-through vs null
  modem) before anything else.

## Protocol summary

Single ASCII characters, from section B 30 of the user's manual (ref. 104435).

| Send | Action |
|---|---|
| `L` / `R` / `P` | Local (stream) / remote (on request) / printer protocol |
| `C` / `B` / `S` | Start test cycle / start sniffing cycle / stop |
| `A` | Autocalibration |
| `U` / `u` | Gross leak mode on / off |
| `V` / `v` | Air vent on / off |
| `T` / `t` | Manual helium peak adjustment |
| `Q` / `q` | Manual emission current adjustment |
| `+` / `-` | Step the selected parameter |
| Ctrl+E | Toggle filament |
| Ctrl+F | Status request (remote protocol) |
| Ctrl+I | Restore factory emission and helium peak values |
| Ctrl+Z | Restore zero |
| `=DA dd mm yy<CR>`, `=TI hh mn ss<CR>` | Set date, time |
| space | List commands |

In the raw command box, type control characters as `^F`, a carriage return as `\r`.

## Not yet checked on a real detector

This was written from the manual and tested against the simulator only.
Things to confirm on the instrument:

- **Local protocol wording.** The manual shows two stream lines,
  `CYCLE OFF / FILAMENT ON` and `FL TEST 1.2 E-8`. `GL TEST` and `LDS TEST`
  lines and a roughing line are assumed to look similar. A line the app does
  not recognise is shown as-is on the panel display and in the log, so tick
  "Log every line", note the real wording, and extend `parse_line()` in
  `alcatel180td/protocol.py`.
- **How faults arrive.** The manual shows the printer ticket `DEFAULT CODE: 200`.
  The app decodes that form (and a bare three-digit code) in any protocol.
- **`T`/`t` and `Q`/`q`** are taken to mean enter/leave the adjustment, by
  analogy with `U`/`u` and `V`/`v`.
- **Units.** The value is shown as mbar·l/s, the unit printed on the tickets.

Codes 010, 203 and 207 are not listed in the manual; unlisted codes are shown
with their family.

## Tests

```
pip install pytest
pytest
```
