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

Web options: `--host`, `--port`, `--no-browser`. The web UI has **no authentication** and can drive the instrument, so it binds to `127.0.0.1` by default and refuses any other `--host` unless you also pass `--allow-remote`. Every request must then arrive on a `localhost` / `127.0.0.1` / `[::1]` name with a matching origin: a page you happen to have open cannot reach the instrument, and neither can a hostile page whose hostname re-resolves to 127.0.0.1 (DNS rebinding). `--allow-remote` waives the local-name rule for the network bind you asked for; the origin rule still applies.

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
| ER41C | 4 | 500 Hz streaming | USB COM | **untested** |
| ER81C | 8 | 500 Hz streaming | USB COM | verified to 200 Hz (see below) |
| ERK1C | 20 | 500 Hz streaming | USB COM | **untested** |
| ER21T | 2 | 2 kHz | USB COM | request/response |
| ER41T | 4 | 2 kHz | USB COM | request/response |

The untested C-series profiles come from the communication manual and assume the same framing, `M=8..15` rate modes and MΩ value scale as ER21C. They are marked "untested" in both UIs and log a warning on Start; check readings against a reference resistor before relying on them. ER21A (TTL serial) and ER21B (Bluetooth only) are not USB virtual-COM devices and are not listed.

The plot's time axis uses each frame's real arrival time, so a board that cannot reach the requested rate (166 Hz at the 500 Hz setting, above) shows the true sample spacing instead of a time axis that runs ~3x fast.

A stream that never produces a first frame within 3 s, or that goes silent for 2 s while the plot still shows the last reading, aborts the acquisition with the cause in the status bar instead of leaving a frozen "live" display. The message names the discarded-frame count when every frame was malformed, since a channel count that does not match the firmware is the usual reason.

Measured on a real ER81C with all eight channels enabled at 115200 baud: 50, 100 and 200 Hz all reach 100 % of the target rate with no bad frames, while the 500 Hz setting only delivers about 166 Hz. Eight channels of `F=U` text exceed the link, so **stay at or below 200 Hz** on an 8-channel board; fewer channels may do better. The achieved rate shown in the status bar is the reliable figure.

Readings that reach a channel's full scale are shown as **OL** (open or out-of-range input) instead of a saturated number such as `2.001 MΩ`. The per-channel limit comes from the device's `R` answer, so a board that does not report resistances simply shows the raw value.

Connecting selects the board the device reported, before either UI says "connected". Picking a different board afterwards is allowed — it is how you try a sibling profile on an untested board — but the channel count then no longer matches the firmware, so every streamed frame is rejected with a `Discarded malformed streaming frame` warning. Both UIs log a warning when the selected board differs from the connected one.

## Interface

Model auto-detection, serial port, baud rate, channel enable state, sample rate and time window are available in both UIs. ER21C-class boards use continuous USB streaming (2/5/10/20/50/100/200/500 Hz); incoming frames are batched before plotting so a 500 Hz stream stays responsive. T-series boards use request/response acquisition. The status bar shows target rate, achieved rate, sample count and bad-frame count. A collapsible palette edits interface and channel colours with HEX input and the system picker; channels beyond the first four get derived colours.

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
