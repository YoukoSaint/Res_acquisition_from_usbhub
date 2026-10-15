# ResHub

Resistance acquisition console for the ER-series USB boards (ER21C, ER41C, ER81C, ERK1C, ER21T, ER41T) over a USB virtual COM port. One entry point, two interchangeable interfaces: a PyQt5 desktop UI and a browser UI.

## Run

```powershell
python -m pip install -r requirements.txt        # Qt desktop UI
python -m pip install -r requirements-web.txt    # browser UI (no PyQt5 needed)

python main.py                    # Qt desktop UI (default)
python main.py --ui web           # browser UI, opens http://localhost:8000/
```

Preview without hardware:

```powershell
python main.py --demo
python main.py --ui web --demo
```

Web options: `--host`, `--port`, `--no-browser`. The web UI has **no authentication** and can drive the instrument, so it binds to `127.0.0.1` by default and refuses any other `--host` unless you also pass `--allow-remote`. Write requests and the WebSocket additionally reject cross-origin browsers, so a web page you happen to have open cannot talk to the instrument.

Both UIs share the same `settings.json` (next to `main.py`) and the same acquisition code (`protocol_Reshub.py`).

## Board selection

The **Board** box lists every supported board as a check box. Exactly one board is active at a time; ticking another one switches to it. The selection is saved, and each board remembers its own sample rate and enabled channels:

```json
"model": "ER41T",
"board_prefs": { "ER41T": { "sample_rate_hz": 250.0, "channels": [0, 2] } }
```

| Board | Channels | Max rate | Transport | Status |
|---|---|---|---|---|
| ER21C | 2 | 500 Hz streaming | USB COM | verified on hardware |
| ER21T | 2 | 2 kHz | USB COM | request/response |
| ER41T | 4 | 2 kHz | USB COM | request/response |
| ER41C | 4 | 500 Hz streaming | USB COM | **untested** |
| ER81C | 8 | 500 Hz streaming | USB COM | **untested** |
| ERK1C | 20 | 500 Hz streaming | USB COM | **untested** |

The three untested C-series profiles come from the communication manual and assume the same framing, `M=8..15` rate modes and MΩ value scale as ER21C. They are marked "untested" in both UIs and log a warning on Start; check readings against a reference resistor before relying on them. ER21A (TTL serial) and ER21B (Bluetooth only) are not USB virtual-COM devices and are not listed.

## Interface

Model auto-detection, serial port, baud rate, channel enable state, sample rate and time window are available in both UIs. ER21C-class boards use continuous USB streaming (2/5/10/20/50/100/200/500 Hz); incoming frames are batched before plotting so a 500 Hz stream stays responsive. T-series boards use request/response acquisition. The status bar shows target rate, achieved rate and sample count. A collapsible palette edits interface and channel colours with HEX input and the system picker; channels beyond the first four get derived colours.

The browser UI serves everything (including uPlot 1.6.31, MIT, `static/vendor/`) from the local process, so it works offline.

See `protocol.md` for the distilled device manual.

## Tests

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest
```

Tests run headless (Qt offscreen) and never touch your real `settings.json`.

## Interface previews

![ER41T four-channel acquisition](screenshots/reshub-main-4ch.png)

![ER21T two-channel acquisition](screenshots/reshub-main-2ch.png)

![Sampling-rate controls](screenshots/reshub-sampling-rate.png)
