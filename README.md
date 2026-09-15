# ResHub

PyQt5 desktop console for live ER21T/ER41T resistance acquisition over a USB virtual COM port.

## Run

```powershell
python -m pip install -r requirements.txt
python main.py
```

Preview without hardware:

```powershell
python main.py --demo
```

The UI exposes model, serial port, baud rate, channel enable state, sample rate and visible time window. ER devices are capped at the documented 2 kHz. The status bar reports achieved USB request rate separately from the configured target. A collapsible right-side palette reproduces the reference project's live HEX/system-picker workflow for interface and channel colors, with JSON persistence.

See `protocol.md` for the distilled device manual and implementation assumptions.

## Interface previews

![ER41T four-channel acquisition](screenshots/reshub-main-4ch.png)

![ER21T two-channel acquisition](screenshots/reshub-main-2ch.png)

![Sampling-rate controls](screenshots/reshub-sampling-rate.png)
