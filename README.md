# ResHub

PyQt5 desktop console for live ER21C/ER21T/ER41T resistance acquisition over a USB virtual COM port.

## Run

```powershell
python -m pip install -r requirements.txt
python main.py
```

Preview without hardware:

```powershell
python main.py --demo
```

The UI exposes model, serial port, baud rate, channel enable state, sample rate and visible time window. It auto-detects a connected ER21C and uses its continuous 2/5/10/20/50/100/200/500 Hz USB modes. Incoming frames are batched before plotting so the two-channel 500 Hz stream remains responsive. T-series devices retain request/response acquisition. The status bar reports target rate, achieved rate and received sample count. A collapsible right-side palette reproduces the reference project's live HEX/system-picker workflow for interface and channel colors, with JSON persistence.

See `protocol.md` for the distilled device manual and implementation assumptions.

## Interface previews

![ER41T four-channel acquisition](screenshots/reshub-main-4ch.png)

![ER21T two-channel acquisition](screenshots/reshub-main-2ch.png)

![Sampling-rate controls](screenshots/reshub-sampling-rate.png)
