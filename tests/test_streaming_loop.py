"""Streaming-loop tests against a fake serial port (no hardware, no pyserial I/O)."""
import threading
import time
import unittest

from protocol_Reshub import (
    DEVICE_PROFILES,
    ProtocolValueError,
    SerialResHub,
    StreamingAcquisitionLoop,
    AcquisitionLoop,
)


class FakePort:
    """The subset of serial.Serial that the streaming loop uses."""

    def __init__(self, chunks, then_silent=True):
        self._chunks = list(chunks)
        self._lock = threading.Lock()
        self.written = []
        self.timeout = 0.05
        self._silent_after = then_silent

    @property
    def in_waiting(self):
        with self._lock:
            return len(self._chunks[0]) if self._chunks else 0

    def read(self, size):
        with self._lock:
            if not self._chunks:
                return b""
            data = self._chunks[0][:size]
            self._chunks[0] = self._chunks[0][size:]
            if not self._chunks[0]:
                self._chunks.pop(0)
            return data

    def write(self, data):
        self.written.append(data)

    def flush(self):
        pass

    def reset_input_buffer(self):
        with self._lock:
            pass


class PacedPort(FakePort):
    """Releases one chunk every `interval` seconds, so arrival spacing is not 1/target_hz."""

    def __init__(self, chunks, interval):
        super().__init__(chunks)
        self._interval = interval
        self._released_at = time.monotonic()

    @property
    def in_waiting(self):
        if time.monotonic() - self._released_at < self._interval:
            return 0
        return super().in_waiting

    def read(self, size):
        data = super().read(size)
        if data:
            self._released_at = time.monotonic()
        return data


def make_device(chunks):
    device = SerialResHub("COM_TEST")
    device._serial = FakePort(chunks)
    return device


def run_loop(profile, channels, chunks, expect_batches=1, timeout=8.0, batch_interval_s=0.01,
             device=None, target_hz=10.0):
    """Run until `expect_batches` arrive (0 = until the loop gives up by itself)."""
    device = device or make_device(chunks)
    batches, errors = [], []
    loop = StreamingAcquisitionLoop(
        device, profile, target_hz, channels,
        lambda samples: batches.extend(samples),
        errors.append,
        batch_interval_s=batch_interval_s,
    )
    loop.start()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        enough = len(batches) >= expect_batches if expect_batches else bool(errors)
        if enough or not loop.is_alive():
            break
        time.sleep(0.02)
    loop.stop()
    loop.join(timeout=2.0)
    return loop, batches, errors


class StreamingLoopTests(unittest.TestCase):
    def test_bare_numbers_use_the_board_scale(self):
        # The ERxxC firmware streams bare MΩ numbers; the profile supplies the scale.
        profile = DEVICE_PROFILES["ER81C"]
        frames = [b"0.068\t2.001\r\n"] * 3
        _loop, batches, errors = run_loop(profile, (0, 6), frames)
        self.assertEqual(errors, [])
        self.assertAlmostEqual(batches[-1].values[0], 68_000.0)
        self.assertAlmostEqual(batches[-1].values[6], 2_001_000.0)

    def test_explicit_prefixes_are_not_scaled_again(self):
        # "1500kΩ" is 1.5 MΩ; multiplying it by the MΩ profile scale would give 1.5 GΩ.
        profile = DEVICE_PROFILES["ER81C"]
        _loop, batches, errors = run_loop(profile, (0, 1), [b"1500k\xce\xa9\t2.0\r\n"] * 2)
        self.assertEqual(errors, [])
        self.assertAlmostEqual(batches[-1].values[0], 1_500_000.0)
        self.assertAlmostEqual(batches[-1].values[1], 2_000_000.0)

    def test_timestamps_follow_arrival_not_the_target_rate(self):
        # The 500 Hz setting on an ER81C really delivers ~166 Hz; spacing the plot by
        # 1/target_hz would make the time axis run fast. Timestamps must be real.
        profile = DEVICE_PROFILES["ER81C"]
        device = SerialResHub("COM_TEST")
        device._serial = PacedPort([b"0.5\r\n"] * 5, interval=0.15)
        _loop, batches, errors = run_loop(profile, (0,), None, expect_batches=3,
                                          device=device, target_hz=500.0)
        self.assertEqual(errors, [])
        span = batches[-1].monotonic_s - batches[0].monotonic_s
        self.assertGreater(span, 0.15)  # ~0.3 s of real time; 1/500 Hz spacing would be far less

    def test_a_stream_that_stops_after_the_first_frame_is_reported(self):
        profile = DEVICE_PROFILES["ER21C"]
        _loop, batches, errors = run_loop(profile, (0,), [b"0.5\r\n", b"0.6\r\n"], expect_batches=0)
        self.assertTrue(batches)
        self.assertEqual(len(errors), 1)
        self.assertIn("stopped", str(errors[0]))
        self.assertIn("2 samples", str(errors[0]))

    def test_wrong_column_count_is_named_in_the_timeout(self):
        # Seven columns while two channels are enabled: every frame is discarded,
        # and the operator must be told that rather than just "no streaming data".
        profile = DEVICE_PROFILES["ER21C"]
        payload = b"\t".join([b"1.0"] * 7) + b"\r\n"
        _loop, _batches, errors = run_loop(profile, (0, 1), [payload] * 200, expect_batches=0)
        self.assertEqual(len(errors), 1)
        self.assertIn("no streaming data", str(errors[0]))
        self.assertIn("malformed frames discarded", str(errors[0]))

    def test_stop_leaves_the_board_in_record_mode(self):
        profile = DEVICE_PROFILES["ER21C"]
        loop, _batches, _errors = run_loop(profile, (0,), [b"0.5\r\n"] * 2)
        port = loop.device._serial
        self.assertIn(b"u", port.written)
        self.assertIn(b"M=0", port.written)


class RequestLoopTests(unittest.TestCase):
    def test_column_mismatch_explains_the_channel_selection(self):
        device = SerialResHub("COM_TEST")
        device.exchange = lambda text, quiet_s=0.25: b"1.0\t2.0\t3.0\t4.0"
        errors = []
        loop = AcquisitionLoop(device, 10.0, (0,), lambda _sample: None, errors.append)
        loop.start()
        deadline = time.monotonic() + 3.0
        while loop.is_alive() and time.monotonic() < deadline:
            loop.join(timeout=0.05)
        loop.stop()
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], ProtocolValueError)
        self.assertIn("1 enabled channel(s)", str(errors[0]))


if __name__ == "__main__":
    unittest.main()
