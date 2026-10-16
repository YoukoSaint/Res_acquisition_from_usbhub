"""ResHub acquisition-device protocol and serial transport.

Commands are ASCII without CR/LF. Sampling payloads can be ASCII or binary;
the desktop application deliberately selects ``F=U`` (engineering values with
units) because it is self-describing and safe to inspect during commissioning.
"""
from __future__ import annotations

from dataclasses import dataclass
import logging
import re
import threading
import time
from typing import Callable, Iterable, Optional

from units import to_ohms, parse_channel_ranges

try:
    import serial
    from serial.tools import list_ports
except ImportError:  # pragma: no cover - documented optional runtime dependency
    serial = None
    list_ports = None


log = logging.getLogger(__name__)
wire_log = logging.getLogger("transport.serial")

MAX_FRAME_BUFFER_BYTES = 64 * 1024  # a stream that never sends CRLF must not grow without bound
FIRST_FRAME_TIMEOUT_S = 3.0         # a board that never starts streaming is broken, not slow
STALL_TIMEOUT_S = 2.0               # the slowest rate (2 Hz) sends a frame every 0.5 s
VALUE_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([^\d\s]*)\s*$")


class ResHubError(RuntimeError):
    """Base protocol error."""


class ProtocolValueError(ResHubError, ValueError):
    """Command or response value violates the documented protocol."""


@dataclass(frozen=True)
class DeviceProfile:
    model: str
    channels: int
    max_sample_rate_hz: float
    resistance_only: bool = True
    streaming: bool = False
    sample_rate_modes: tuple[tuple[float, int], ...] = ()
    value_scale_to_ohms: float = 1.0
    series: str = ""
    # Extra channel the firmware exposes for its supply voltage; it is switched
    # off before streaming so it does not show up as an additional column.
    supply_channel: Optional[int] = None
    # True when the profile comes from the manual only and has not been run on hardware.
    experimental: bool = False
    note: str = ""


STREAM_MODES = ((2, 8), (5, 9), (10, 10), (20, 11), (50, 12), (100, 13), (200, 14), (500, 15))
_UNTESTED_C_SERIES = (
    "Taken from the communication manual and not yet exercised on hardware. "
    "Assumes the ER21C streaming framing and MΩ value scale."
)
# Measured on a real ER81C with all eight channels enabled at 115200 baud.
_ER81C_MEASURED = (
    "Measured on hardware: eight channels stream with no bad frames at the full "
    "rate up to 200 Hz. The 500 Hz mode only reaches about 166 Hz because eight "
    "channels exceed the 115200 baud link, so stay at or below 200 Hz."
)

# Boards that appear in the UI's board selector, in display order. ER21A (TTL
# serial) and ER21B (Bluetooth only) are not USB virtual-COM devices and are
# intentionally not listed.
DEVICE_PROFILES = {
    "ER21C": DeviceProfile(
        "ER21C",
        channels=2,
        max_sample_rate_hz=500.0,
        streaming=True,
        sample_rate_modes=STREAM_MODES,
        value_scale_to_ohms=1_000_000.0,
        series="C",
        supply_channel=2,
    ),
    "ER41C": DeviceProfile(
        "ER41C", channels=4, max_sample_rate_hz=500.0, streaming=True,
        sample_rate_modes=STREAM_MODES, value_scale_to_ohms=1_000_000.0,
        series="C", supply_channel=4, experimental=True, note=_UNTESTED_C_SERIES,
    ),
    "ER81C": DeviceProfile(
        "ER81C", channels=8, max_sample_rate_hz=500.0, streaming=True,
        sample_rate_modes=STREAM_MODES, value_scale_to_ohms=1_000_000.0,
        series="C", supply_channel=8, note=_ER81C_MEASURED,
    ),
    "ERK1C": DeviceProfile(
        "ERK1C", channels=20, max_sample_rate_hz=500.0, streaming=True,
        sample_rate_modes=STREAM_MODES, value_scale_to_ohms=1_000_000.0,
        series="C", supply_channel=20, experimental=True,
        note=_UNTESTED_C_SERIES + " Minimum range is 500 Ω.",
    ),
    "ER21T": DeviceProfile("ER21T", channels=2, max_sample_rate_hz=2000.0, series="T"),
    "ER41T": DeviceProfile("ER41T", channels=4, max_sample_rate_hz=2000.0, series="T"),
}
MAX_CHANNELS = max(profile.channels for profile in DEVICE_PROFILES.values())


def profile_summary(profile: DeviceProfile) -> dict:
    """JSON-friendly description of a board for the web UI."""
    return {
        "model": profile.model,
        "series": profile.series,
        "channels": profile.channels,
        "max_sample_rate_hz": profile.max_sample_rate_hz,
        "streaming": profile.streaming,
        "sample_rates": [rate for rate, _ in profile.sample_rate_modes],
        "experimental": profile.experimental,
        "note": profile.note,
    }


@dataclass(frozen=True)
class Sample:
    monotonic_s: float
    values: tuple[float, ...]
    units: tuple[str, ...]


def command(text: str) -> bytes:
    """Encode a command exactly as required: ASCII and no line terminator."""
    if not text or any(ch in text for ch in "\r\n"):
        raise ProtocolValueError("command must be non-empty and contain no CR/LF")
    try:
        return text.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ProtocolValueError("command must contain ASCII only") from exc


def sample_period_us(sample_rate_hz: float, profile: DeviceProfile) -> int:
    if not 0 < sample_rate_hz <= profile.max_sample_rate_hz:
        raise ProtocolValueError(
            f"sample rate must be > 0 and <= {profile.max_sample_rate_hz:g} Hz for {profile.model}"
        )
    period = round(1_000_000.0 / sample_rate_hz)
    return max(1, min(period, 4_294_967_295))


def sample_rate_command(sample_rate_hz: float, profile: DeviceProfile) -> bytes:
    return command(f"P={sample_period_us(sample_rate_hz, profile)}")


def streaming_mode(sample_rate_hz: float, profile: DeviceProfile) -> int:
    """Return the ERxxC storage-mode number for an exact supported rate."""
    for rate, mode in profile.sample_rate_modes:
        if abs(sample_rate_hz - rate) < 1e-9:
            return mode
    choices = ", ".join(f"{rate:g}" for rate, _ in profile.sample_rate_modes)
    raise ProtocolValueError(f"{profile.model} sample rate must be one of: {choices} Hz")


def channel_state_command(channel: int, enabled: bool, profile: DeviceProfile) -> bytes:
    if not 0 <= channel < profile.channels:
        raise ProtocolValueError(f"channel must be in 0..{profile.channels - 1}")
    return command(f"S{channel}={int(enabled)}")


def parse_analog_sample(payload: bytes | str, expected_channels: Optional[int] = None) -> Sample:
    """Parse F=A/F=U response separated by TAB (or configured comma)."""
    if isinstance(payload, bytes):
        for encoding in ("utf-8", "gb18030", "ascii"):
            try:
                text = payload.decode(encoding, errors="strict")
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ProtocolValueError("sample response is not valid UTF-8, GB18030, or ASCII")
    else:
        text = payload
    text = text.strip("\x00\r\n ")
    if not text:
        raise ProtocolValueError("empty sample response")
    fields = text.split("\t") if "\t" in text else text.split(",")
    if expected_channels is not None and len(fields) != expected_channels:
        raise ProtocolValueError(f"expected {expected_channels} values, got {len(fields)}")
    values: list[float] = []
    units: list[str] = []
    for field in fields:
        match = VALUE_RE.match(field)
        if not match:
            raise ProtocolValueError(f"invalid analog value: {field!r}")
        values.append(float(match.group(1)))
        # Empty when the field carried no prefix; a caller that knows the board
        # then applies the documented scale instead of guessing a prefix.
        units.append(match.group(2))
    return Sample(time.monotonic(), tuple(values), tuple(units))


def parse_digital_sample(
    payload: bytes | str,
    gains: Iterable[float],
    shunts: Iterable[int],
) -> Sample:
    """Apply manual formula: analog = digital * gain * shunt / 1000."""
    text = payload.decode("ascii", errors="strict") if isinstance(payload, bytes) else payload
    raw = [int(part.strip()) for part in text.strip().replace(",", "\t").split("\t")]
    gains_tuple, shunts_tuple = tuple(gains), tuple(shunts)
    if not (len(raw) == len(gains_tuple) == len(shunts_tuple)):
        raise ProtocolValueError("digital values, gains and shunts must have equal lengths")
    values = tuple(v * g * w / 1000.0 for v, g, w in zip(raw, gains_tuple, shunts_tuple))
    return Sample(time.monotonic(), values, tuple("Ω" for _ in values))


class SerialResHub:
    """Thread-safe request/response wrapper for one USB virtual COM device."""

    def __init__(self, port: str, baudrate: int = 115200, timeout_s: float = 0.25):
        if serial is None:
            raise ResHubError("pyserial is not installed")
        self.port = port
        self.baudrate = baudrate
        self.timeout_s = timeout_s
        self._serial = None
        self._lock = threading.Lock()
        self.device_info = ""
        # channel index -> full-scale resistance in ohms, filled by
        # query_channel_ranges(); empty when the firmware does not report it.
        self.channel_ranges: dict[int, float] = {}

    @staticmethod
    def available_ports() -> list[tuple[str, str]]:
        if list_ports is None:
            return []
        return [(p.device, p.description or "USB serial device") for p in list_ports.comports()]

    @property
    def is_open(self) -> bool:
        return bool(self._serial and self._serial.is_open)

    def open(self) -> None:
        started = time.perf_counter()
        self._serial = serial.Serial(self.port, self.baudrate, timeout=self.timeout_s)
        log.info(
            "[transport=serial][addr=%s] Connected (baud=%d, latency=%.1f ms)",
            self.port, self.baudrate, (time.perf_counter() - started) * 1000,
        )

    def identify(self) -> str:
        # `I` is a long, multi-packet response. CH340 can leave >12 ms gaps
        # between USB packets, so use a wider quiet window than short ACKs.
        payload = self.exchange("I", quiet_s=0.05)
        text = payload.decode("gb18030", errors="replace")
        self.device_info = text
        match = re.search(r"Device name:\s*([A-Za-z0-9_-]+)", text)
        if not match:
            raise ProtocolValueError("device information did not contain a model name")
        return match.group(1).upper()

    def query_channel_ranges(self) -> dict[int, float]:
        """Ask the device for each channel's range (`R`) and keep the limits.

        Best effort: firmware that ignores `R`, or answers in a unit that is
        not a resistance, simply leaves the limits unknown and the UIs show the
        raw reading instead of ``OL``.
        """
        try:
            # One line per channel (nine on an ER81C), so this is the same
            # multi-packet case as `I`: a short quiet window can cut the answer
            # off mid-list and silently drop the limits of the later channels.
            payload = self.exchange("R", quiet_s=0.05)
        except Exception as exc:
            log.warning(
                "[transport=serial][addr=%s] Channel range query failed: %s", self.port, exc
            )
            self.channel_ranges = {}
            return self.channel_ranges
        self.channel_ranges = parse_channel_ranges(payload.decode("gb18030", errors="replace"))
        log.info(
            "[transport=serial][addr=%s] Channel full-scale resistances (ohms): %s",
            self.port, self.channel_ranges,
        )
        return self.channel_ranges

    def validate_configuration(self, profile: DeviceProfile) -> None:
        """Reject erased/invalid resistance calibration before acquisition."""
        if not profile.streaming or not self.device_info:
            return
        invalid = []
        missing = []
        for channel in range(profile.channels):
            match = re.search(
                # ER21C reports "Calib/Shunt"; ER81C reports "Offset/Gain" for the same two values.
                rf"CH{channel}\s*->.*?(?:Calib|Offset):\s*(-?\d+).*?(?:Shunt|Gain):\s*(-?\d+)",
                self.device_info,
            )
            if not match:
                missing.append(f"CH{channel}")
            elif int(match.group(1)) <= 0 or int(match.group(2)) <= 0:
                invalid.append(f"CH{channel}")
        if missing:
            raise ProtocolValueError(
                "incomplete device information for " + ", ".join(missing)
                + "; reconnect and retry"
            )
        if invalid:
            raise ProtocolValueError(
                "invalid device calibration for " + ", ".join(invalid)
                + "; restore calibration before sampling"
            )

    def close(self) -> None:
        if self._serial:
            self._serial.close()
            log.info("[transport=serial][addr=%s] Disconnected", self.port)
        self.device_info = ""
        self.channel_ranges = {}

    def exchange(self, text: str, quiet_s: float = 0.012) -> bytes:
        port = self._serial
        if port is None or not port.is_open:
            raise ResHubError("serial port is not open")
        tx = command(text)
        with self._lock:
            port.reset_input_buffer()
            port.write(tx)
            port.flush()
            wire_log.debug("[transport=serial][addr=%s] TX command=%s bytes=%d", self.port, text, len(tx))
            deadline = time.monotonic() + self.timeout_s
            last_rx = None
            chunks: list[bytes] = []
            while time.monotonic() < deadline:
                waiting = port.in_waiting
                if waiting:
                    chunks.append(port.read(waiting))
                    last_rx = time.monotonic()
                elif last_rx is not None and time.monotonic() - last_rx >= quiet_s:
                    break
                else:
                    time.sleep(0.001)
        payload = b"".join(chunks)
        wire_log.debug("[transport=serial][addr=%s] RX bytes=%d", self.port, len(payload))
        if not payload:
            raise TimeoutError(f"no response from {self.port} for command {text}")
        return payload

    def exchange_retry(self, text: str, attempts: int = 2) -> bytes:
        """Exchange a configuration command, tolerating one firmware timing miss."""
        last_error = None
        for attempt in range(attempts):
            try:
                return self.exchange(text)
            except TimeoutError as exc:
                last_error = exc
                if attempt + 1 < attempts:
                    log.warning(
                        "[transport=serial][addr=%s] Retrying command=%s after timeout",
                        self.port, text,
                    )
                    time.sleep(0.08)
        raise last_error  # type: ignore[misc]

    def configure(
        self,
        profile: DeviceProfile,
        sample_rate_hz: float,
        active_channels: Optional[Iterable[int]] = None,
    ) -> None:
        if profile.streaming:
            # ERxxC storage mode streams continuously after a single `u` command.
            # Force record mode first so a prior run cannot leave the stream toggled.
            self.exchange_retry("M=0")
            time.sleep(0.05)
            active = set(range(profile.channels) if active_channels is None else active_channels)
            for channel in range(profile.channels):
                self.exchange_retry(f"S{channel}={int(channel in active)}")
            self._disable_supply_channel(profile)
            # Streaming framing is persistent on the device; normalize it every run.
            self.exchange_retry("O=0")
            self.exchange_retry("F=\t")
            self.exchange_retry("F=A")
            self.exchange_retry("F=0")
            self.exchange_retry(f"M={streaming_mode(sample_rate_hz, profile)}")
            # The ER21C firmware needs a short mode-switch settling interval;
            # a start byte sent immediately after the acknowledgement can be lost.
            time.sleep(0.08)
            return
        # T-series: F=U gives values plus units; P controls TF-card sampling period.
        self.exchange("F=U")
        self.exchange(sample_rate_command(sample_rate_hz, profile).decode("ascii"))

    def _disable_supply_channel(self, profile: DeviceProfile) -> None:
        """Keep the firmware's supply-voltage pseudo channel out of the stream.

        ER21C exposes it as CH2 although it is not a sensor channel. For
        experimental profiles the equivalent channel number is a guess, so a
        missing acknowledgement is logged instead of aborting the run.
        """
        if profile.supply_channel is None:
            return
        try:
            self.exchange_retry(f"S{profile.supply_channel}=0")
        except TimeoutError:
            if not profile.experimental:
                raise
            log.warning(
                "[transport=serial][addr=%s] %s did not acknowledge S%d=0; continuing (experimental profile)",
                self.port, profile.model, profile.supply_channel,
            )

    def acquire_once(self, active_channels: int) -> Sample:
        return parse_analog_sample(self.exchange("u"), expected_channels=active_channels)


class AcquisitionLoop(threading.Thread):
    """Responsive request loop; reports real achieved rate instead of promising 2 kHz."""

    def __init__(
        self,
        device: SerialResHub,
        target_hz: float,
        active_channels: Iterable[int],
        on_sample: Callable[[Sample], None],
        on_error: Callable[[Exception], None],
    ):
        super().__init__(name="reshub-acquisition", daemon=True)
        self.device = device
        self.target_hz = target_hz
        self.active_channels = tuple(active_channels)
        self.on_sample = on_sample
        self.on_error = on_error
        self._stop_event = threading.Event()
        self.samples = 0
        self.started_at = 0.0

    def stop(self) -> None:
        self._stop_event.set()

    def _acquire_once(self, active_channels: int) -> Sample:
        try:
            return self.device.acquire_once(active_channels)
        except ProtocolValueError as exc:
            raise ProtocolValueError(
                f"{exc} — the answer does not match the {active_channels} enabled "
                f"channel(s); T-series firmware streams every channel it has, so enable "
                f"all of them"
            ) from exc

    @property
    def actual_hz(self) -> float:
        elapsed = time.monotonic() - self.started_at
        return self.samples / elapsed if self.started_at and elapsed > 0 else 0.0

    def run(self) -> None:
        self.started_at = time.monotonic()
        if self.target_hz <= 0:
            # Nothing downstream guards this, and a ZeroDivisionError raised here
            # would kill the thread without ever reaching on_error.
            self.on_error(ProtocolValueError("sample rate must be greater than zero"))
            return
        period = 1.0 / self.target_hz
        log.info(
            "Acquisition started (target=%.1f Hz, period=%.3f ms, channels=%d)",
            self.target_hz, period * 1000, len(self.active_channels),
        )
        try:
            while not self._stop_event.is_set():
                tick = time.monotonic()
                try:
                    compact = self._acquire_once(len(self.active_channels))
                    width = max(self.active_channels, default=-1) + 1
                    values = [float("nan")] * width
                    units = ["Ω"] * width
                    for source, channel in enumerate(self.active_channels):
                        values[channel] = compact.values[source]
                        units[channel] = compact.units[source]
                    sample = Sample(compact.monotonic_s, tuple(values), tuple(units))
                except Exception as exc:
                    self.on_error(exc)
                    break
                self.samples += 1
                self.on_sample(sample)
                self._stop_event.wait(max(0.0, period - (time.monotonic() - tick)))
        finally:
            elapsed = time.monotonic() - self.started_at
            log.info(
                "Acquisition stopped: %d samples in %.1f s (target=%.1f Hz, actual=%.1f Hz, dropped=0)",
                self.samples, elapsed, self.target_hz, self.actual_hz,
            )


class StreamingAcquisitionLoop(threading.Thread):
    """Read an ERxxC continuous CRLF-delimited stream and emit UI-sized batches."""

    def __init__(
        self,
        device: SerialResHub,
        profile: DeviceProfile,
        target_hz: float,
        active_channels: Iterable[int],
        on_batch: Callable[[tuple[Sample, ...]], None],
        on_error: Callable[[Exception], None],
        batch_interval_s: float = 0.05,
    ):
        super().__init__(name="reshub-streaming-acquisition", daemon=True)
        self.device = device
        self.profile = profile
        self.target_hz = target_hz
        self.active_channels = tuple(active_channels)
        self.on_batch = on_batch
        self.on_error = on_error
        self.batch_interval_s = batch_interval_s
        self._stop_event = threading.Event()
        self.samples = 0
        self.bad_frames = 0
        self.started_at = 0.0
        self.first_frame_at = 0.0
        self.last_frame_at = 0.0

    def stop(self) -> None:
        self._stop_event.set()

    @property
    def actual_hz(self) -> float:
        elapsed = self.last_frame_at - self.first_frame_at
        return (self.samples - 1) / elapsed if self.samples > 1 and elapsed > 0 else 0.0

    def run(self) -> None:
        self.started_at = time.monotonic()
        buffer = bytearray()
        batch: list[Sample] = []
        last_emit = self.started_at
        serial_port = self.device._serial
        if serial_port is None:
            self.on_error(ResHubError("serial port is not open"))
            return
        log.info(
            "Streaming acquisition started (model=%s, target=%.1f Hz, channels=%d)",
            self.profile.model, self.target_hz, len(self.active_channels),
        )
        try:
            with self.device._lock:
                serial_port.timeout = 0.05
                serial_port.reset_input_buffer()
                serial_port.write(b"u")
                serial_port.flush()
                retried_start = False
                saw_stream_activity = False
                while not self._stop_event.is_set():
                    waiting = serial_port.in_waiting
                    if waiting:
                        saw_stream_activity = True
                        buffer.extend(serial_port.read(waiting))
                        if len(buffer) > MAX_FRAME_BUFFER_BYTES:
                            self.bad_frames += 1
                            log.warning(
                                "Discarded %d bytes without a frame terminator (count=%d)",
                                len(buffer), self.bad_frames,
                            )
                            buffer.clear()
                    else:
                        time.sleep(0.0005)

                    while b"\r\n" in buffer:
                        raw, _, remainder = buffer.partition(b"\r\n")
                        buffer[:] = remainder
                        if not raw or raw.startswith(b"OK"):
                            continue
                        try:
                            compact = parse_analog_sample(bytes(raw), expected_channels=len(self.active_channels))
                        except ProtocolValueError as exc:
                            self.bad_frames += 1
                            if self.bad_frames == 1 or self.bad_frames % 100 == 0:
                                log.warning(
                                    "Discarded malformed streaming frame (count=%d, hex=%s): %s",
                                    self.bad_frames, bytes(raw).hex(), exc,
                                )
                            continue
                        received_at = time.monotonic()
                        if not self.first_frame_at:
                            self.first_frame_at = received_at
                        self.last_frame_at = received_at
                        # Timestamp each frame with its real arrival time. Spacing the
                        # plot by 1/target_hz would compress the axis whenever the board
                        # cannot reach the requested rate (an ER81C at the 500 Hz setting
                        # delivers ~166 Hz, which would read as a 3x fast time axis).
                        timestamp = received_at
                        width = max(self.active_channels, default=-1) + 1
                        values = [float("nan")] * width
                        units = ["Ω"] * width
                        for source, channel in enumerate(self.active_channels):
                            raw_value = compact.values[source]
                            prefix = compact.units[source]
                            # An explicit prefix is authoritative; a bare number
                            # is in the board's documented scale (MΩ for ERxxC).
                            values[channel] = (
                                to_ohms(raw_value, prefix) if prefix
                                else raw_value * self.profile.value_scale_to_ohms
                            )
                        batch.append(Sample(timestamp, tuple(values), tuple(units)))
                        self.samples += 1

                    now = time.monotonic()
                    if batch and now - last_emit >= self.batch_interval_s:
                        self.on_batch(tuple(batch))
                        batch.clear()
                        last_emit = now
                    if not self.first_frame_at and now - self.started_at > FIRST_FRAME_TIMEOUT_S:
                        raise TimeoutError(
                            f"no streaming data from {self.device.port} after "
                            f"{FIRST_FRAME_TIMEOUT_S:g} seconds"
                            + (f" ({self.bad_frames:,} malformed frames discarded — check the "
                               f"selected board's channel count)" if self.bad_frames else "")
                        )
                    if self.first_frame_at and now - self.last_frame_at > STALL_TIMEOUT_S:
                        # Without this the UI keeps showing the last reading, the
                        # achieved rate and the sample count as if still live.
                        raise TimeoutError(
                            f"streaming from {self.device.port} stopped: no frame for "
                            f"{STALL_TIMEOUT_S:g} seconds ({self.samples:,} samples received)"
                        )
                    if (
                        not self.first_frame_at
                        and not saw_stream_activity
                        and not retried_start
                        and now - self.started_at > 1.75
                    ):
                        serial_port.write(b"u")
                        serial_port.flush()
                        retried_start = True

                if batch:
                    self.on_batch(tuple(batch))
        except Exception as exc:
            self.on_error(exc)
        finally:
            # M=0 stops storage-mode streaming and also recovers timeout/error paths.
            try:
                serial_port.timeout = self.device.timeout_s  # restore after the 50 ms streaming timeout
                serial_port.write(b"M=0")
                serial_port.flush()
                time.sleep(0.08)
                serial_port.reset_input_buffer()
            except Exception:
                log.exception("Failed to return %s to record mode", self.device.port)
            elapsed = time.monotonic() - self.started_at
            log.info(
                "Streaming acquisition stopped: %d samples in %.1f s (target=%.1f Hz, actual=%.1f Hz)",
                self.samples, elapsed, self.target_hz, self.actual_hz,
            )
