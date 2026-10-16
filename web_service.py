"""Acquisition service behind the web UI (no FastAPI imports, easy to test).

Owns the serial device and the worker thread, and fans samples out to every
connected browser through bounded per-client queues, so one slow browser can
never stall the acquisition thread or the other browsers.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
from typing import Any, Iterable, Optional, Sequence, Union

from demo_source import demo_values
from protocol_Reshub import (
    AcquisitionLoop, DEVICE_PROFILES, DeviceProfile, ProtocolValueError, Sample,
    SerialResHub, StreamingAcquisitionLoop, streaming_mode,
)
from units import GREEK_OMEGA, to_ohms

log = logging.getLogger(__name__)
audit_log = logging.getLogger("audit.user")

CLIENT_QUEUE_SIZE = 256      # messages buffered per browser before the oldest are dropped
STATS_INTERVAL_S = 0.5
DEMO_MAX_TICK_HZ = 60.0
JOIN_TIMEOUT_S = 2.0


class ServiceError(Exception):
    """A request the service refuses; ``status`` maps to the HTTP status code."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def validate_run(model: str, rate_hz: float, channels: Iterable[int]) -> tuple[DeviceProfile, tuple[int, ...]]:
    """Check a start request against the board profile; return it normalised."""
    profile = DEVICE_PROFILES.get(model)
    if profile is None:
        raise ServiceError(f"unknown board: {model}", 422)
    active = tuple(sorted(set(channels)))
    if not active:
        raise ServiceError("enable at least one channel", 422)
    if active[0] < 0 or active[-1] >= profile.channels:
        raise ServiceError(f"{model} has channels 0..{profile.channels - 1}", 422)
    try:
        if profile.sample_rate_modes:
            streaming_mode(rate_hz, profile)
        elif not 0 < rate_hz <= profile.max_sample_rate_hz:
            raise ProtocolValueError(
                f"sample rate must be > 0 and <= {profile.max_sample_rate_hz:g} Hz for {model}"
            )
    except ProtocolValueError as exc:
        raise ServiceError(str(exc), 422) from exc
    return profile, active


def _warn_on_model_mismatch(detected: Optional[str], requested: str) -> None:
    """Driving a board with another board's profile silently loses frames.

    The channel count differs, so the firmware streams what *it* has enabled
    while the parser expects the requested profile's width. Selecting a
    sibling profile can still be deliberate, so this only warns.
    """
    if detected and detected != requested:
        log.warning(
            "Board %s is connected but %s is selected; frames may be parsed with the wrong "
            "channel count — select %s unless you mean to use another profile",
            detected, requested, detected,
        )


def _finite_or_none(value: float) -> Optional[float]:
    return value if math.isfinite(value) else None  # JSON has no NaN/Infinity


def batch_message(samples: Sequence[Sample], origin: float, convert_units: bool) -> dict:
    """Column-oriented JSON payload: ``t`` plus one list per channel that has data."""
    times = [round(max(0.0, s.monotonic_s - origin), 6) for s in samples]
    width = max((len(s.values) for s in samples), default=0)
    channels: dict[str, list] = {}
    for channel in range(width):
        column = []
        for sample in samples:
            value = sample.values[channel] if channel < len(sample.values) else float("nan")
            if convert_units:
                unit = sample.units[channel] if channel < len(sample.units) else GREEK_OMEGA
                value = to_ohms(value, unit)
            column.append(_finite_or_none(value))
        if any(item is not None for item in column):
            channels[str(channel)] = column
    return {"type": "batch", "t": times, "ch": channels}


class ClientLogHandler(logging.Handler):
    """Mirror application log lines into the browser log pane."""

    IGNORED_PREFIXES = ("uvicorn", "asyncio", "httpx", "httpcore", "websockets")

    def __init__(self, post):
        super().__init__(logging.INFO)
        self._post = post

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith(self.IGNORED_PREFIXES):
            return
        try:
            self._post({"type": "log", "message": self.format(record)})
        except Exception:  # never let a log line break the caller
            self.handleError(record)


class AcquisitionService:
    def __init__(self, demo: bool = False):
        self.demo = demo
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._lock: Optional[asyncio.Lock] = None
        self._clients: set[asyncio.Queue] = set()
        self._device: Optional[SerialResHub] = None
        self._worker: Any = None
        self._demo_task: Optional[asyncio.Task] = None
        self._stats_task: Optional[asyncio.Task] = None
        self._tasks: set[asyncio.Task] = set()   # internal stop tasks, kept from the GC
        self._running = False
        self._model: Optional[str] = None
        self._port: Optional[str] = None
        self._detected: Optional[str] = None
        self._full_scales: dict[int, float] = {}
        self._target_hz = 0.0
        self._origin = 0.0
        self._convert_units = False
        self._demo_started = 0.0
        self._demo_samples = 0

    @property
    def _guard(self) -> asyncio.Lock:
        # Created in start_background(): on Python 3.9 a Lock binds to the loop
        # that is current at construction time, which must be the serving loop.
        if self._lock is None:
            raise RuntimeError("AcquisitionService.start_background() has not been awaited")
        return self._lock

    # ── lifecycle ───────────────────────────────────────────────────
    async def start_background(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._lock = asyncio.Lock()
        self._stats_task = asyncio.create_task(self._stats_loop())

    async def shutdown(self) -> None:
        if self._stats_task:
            self._stats_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._stats_task
            self._stats_task = None
        await self.disconnect()

    # ── client fan-out ──────────────────────────────────────────────
    def add_client(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=CLIENT_QUEUE_SIZE)
        self._clients.add(queue)
        queue.put_nowait(self.state_message())
        return queue

    def remove_client(self, queue: asyncio.Queue) -> None:
        self._clients.discard(queue)

    def publish(self, message: dict) -> None:
        """Deliver to every client; a full queue drops its oldest message."""
        for queue in list(self._clients):
            if queue.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            queue.put_nowait(message)

    def post_message(self, message: dict) -> None:
        """Thread-safe ``publish`` for worker threads and logging."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(self.publish, message)

    # ── state ───────────────────────────────────────────────────────
    @property
    def connected(self) -> bool:
        return bool(self._device and self._device.is_open)

    def state_message(self) -> dict:
        return {
            "type": "status", "running": self._running, "connected": self.connected,
            "demo": self.demo, "model": self._model, "port": self._port,
            # The model the device reported, so the UI can select that board as
            # soon as it sees "connected" — before the user can press Start.
            "detected": self._detected,
            # JSON object keys are strings; the browser indexes by channel number.
            "full_scale_ohms": {str(channel): limit for channel, limit in self._full_scales.items()},
        }

    def _publish_state(self) -> None:
        self.publish(self.state_message())

    async def list_ports(self) -> list[dict]:
        ports = await asyncio.to_thread(SerialResHub.available_ports)
        return [{"device": device, "description": description} for device, description in ports]

    # ── commands ────────────────────────────────────────────────────
    async def connect(self, port: str, baudrate: int) -> str:
        if self.demo:
            raise ServiceError("demo mode has no hardware to connect to", 409)
        async with self._guard:
            known = {device for device, _ in await asyncio.to_thread(SerialResHub.available_ports)}
            if port not in known:  # pyserial would also accept URL handlers such as socket://
                raise ServiceError(f"unknown serial port: {port}", 422)
            await self._disconnect_locked()
            device = SerialResHub(port, baudrate)
            try:
                await asyncio.to_thread(device.open)
                detected = await asyncio.to_thread(device.identify)
                if detected in DEVICE_PROFILES:
                    device.validate_configuration(DEVICE_PROFILES[detected])
                else:
                    log.warning("Connected device model is not in the local profile list: %s", detected)
                self._full_scales = await asyncio.to_thread(device.query_channel_ranges)
            except Exception as exc:
                await asyncio.to_thread(device.close)
                log.error("Connect failed on %s: %s", port, exc)
                raise ServiceError(str(exc), 502) from exc
            self._device, self._port = device, port
            self._detected = detected if detected in DEVICE_PROFILES else None
            audit_log.info("USER_ACTION | user=local-ui | action=connect | resource=%s | result=SUCCESS", port)
            self._publish_state()
            return detected

    async def disconnect(self) -> None:
        async with self._guard:
            await self._disconnect_locked()

    async def _disconnect_locked(self) -> None:
        await self._stop_locked()
        device, self._device, self._port = self._device, None, None
        self._detected = None
        self._full_scales = {}
        if device is not None:
            await asyncio.to_thread(device.close)
        self._publish_state()

    async def start(self, model: str, rate_hz: float, channels: Sequence[int]) -> None:
        profile, active = validate_run(model, rate_hz, channels)
        async with self._guard:
            if self._running:
                raise ServiceError("acquisition is already running", 409)
            self._model, self._target_hz = model, rate_hz
            _warn_on_model_mismatch(self._detected, model)
            self._origin = time.monotonic()
            self._convert_units = not profile.streaming
            if self.demo:
                self._demo_samples, self._demo_started = 0, time.monotonic()
                self._demo_task = asyncio.create_task(self._demo_loop(profile, rate_hz, active))
                log.info("Acquisition started (mode=demo, model=%s, target=%.1f Hz, channels=%d)",
                         model, rate_hz, len(active))
            else:
                await self._start_device(profile, rate_hz, active)
            self._running = True
            self.publish({"type": "reset"})
            self._publish_state()

    async def _start_device(self, profile: DeviceProfile, rate_hz: float, active: tuple[int, ...]) -> None:
        device = self._device
        if device is None or not device.is_open:
            raise ServiceError("connect a device first", 409)
        if profile.experimental:
            log.warning("%s profile is untested on hardware; verify readings against a reference resistor",
                        profile.model)
        try:
            await asyncio.to_thread(device.configure, profile, rate_hz, active)
        except Exception as exc:
            log.error("Configure failed for %s: %s", profile.model, exc)
            raise ServiceError(str(exc), 502) from exc
        worker: Union[StreamingAcquisitionLoop, AcquisitionLoop]
        if profile.streaming:
            worker = StreamingAcquisitionLoop(
                device, profile, rate_hz, active,
                lambda samples: self.post_message(batch_message(samples, self._origin, False)),
                lambda exc: self._post_call(self._on_worker_error, exc),
            )
        else:
            worker = AcquisitionLoop(
                device, rate_hz, active,
                lambda sample: self.post_message(batch_message([sample], self._origin, True)),
                lambda exc: self._post_call(self._on_worker_error, exc),
            )
        worker.start()
        self._worker = worker

    def _post_call(self, function, *args) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(function, *args)

    def _on_worker_error(self, exc: Exception) -> None:
        log.error("Acquisition operation failed: %s", exc)
        self.publish({"type": "error", "message": str(exc)})
        task = asyncio.ensure_future(self._stop_quietly())
        self._tasks.add(task)                       # keep a strong reference: GC would kill it
        task.add_done_callback(self._tasks.discard)

    async def _stop_quietly(self) -> None:
        """Stop from a worker callback, where a failure has nowhere to go."""
        try:
            await self.stop()
        except Exception:
            log.exception("Could not stop after a worker error")

    async def stop(self) -> None:
        async with self._guard:
            await self._stop_locked()

    async def _stop_locked(self) -> None:
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.stop()
            await asyncio.to_thread(worker.join, JOIN_TIMEOUT_S)
            if worker.is_alive():
                # Closing the port under a live reader wedges the driver and
                # deadlocks the next start on the device lock, so leave both the
                # worker and the port alone and let the caller report the stall.
                self._worker = worker
                raise ServiceError("acquisition thread did not stop; the serial port is still busy", 503)
        task, self._demo_task = self._demo_task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if self._running:
            self._running = False
            self._publish_state()

    # ── background loops ────────────────────────────────────────────
    async def _demo_loop(self, profile: DeviceProfile, rate_hz: float, active: tuple[int, ...]) -> None:
        interval = 1.0 / min(rate_hz, DEMO_MAX_TICK_HZ)
        counter = 0
        while True:
            counter += 1
            raw = demo_values(counter, profile.channels)
            values = tuple(value if index in active else float("nan") for index, value in enumerate(raw))
            sample = Sample(time.monotonic(), values, tuple(GREEK_OMEGA for _ in values))
            self._demo_samples += 1
            self.publish(batch_message([sample], self._origin, False))
            await asyncio.sleep(interval)

    async def _stats_loop(self) -> None:
        while True:
            await asyncio.sleep(STATS_INTERVAL_S)
            if not self._running:
                continue
            worker = self._worker
            if worker is not None and not worker.is_alive():
                # The thread ended without reporting an error: without this the
                # UI would keep saying "Acquiring" over frozen numbers.
                log.error("Acquisition thread stopped on its own")
                self.publish({"type": "error", "message": "acquisition thread stopped unexpectedly"})
                await self._stop_quietly()
                continue
            if worker is not None:
                actual, samples = worker.actual_hz, worker.samples
                bad = getattr(worker, "bad_frames", 0)
            elif self._demo_task is not None:   # demo: keyed on the task, not on a missing worker
                elapsed = time.monotonic() - self._demo_started
                samples = self._demo_samples
                actual, bad = (samples / elapsed if elapsed > 0 else 0.0), 0
            else:                               # a stop is in flight; keep the last figures
                continue
            self.publish({"type": "stats", "target": self._target_hz, "actual": actual,
                          "samples": samples, "bad": bad})
