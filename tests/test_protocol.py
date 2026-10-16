import unittest

from protocol_Reshub import (
    DEVICE_PROFILES, ProtocolValueError, channel_state_command, command,
    SerialResHub, parse_analog_sample, parse_digital_sample, sample_period_us,
    streaming_mode,
)


class ProtocolTests(unittest.TestCase):
    def test_commands_have_no_terminator(self):
        self.assertEqual(command("F=U"), b"F=U")
        with self.assertRaises(ProtocolValueError): command("u\r\n")

    def test_er_maximum_rate(self):
        self.assertEqual(sample_period_us(2000, DEVICE_PROFILES["ER41T"]), 500)
        with self.assertRaises(ProtocolValueError): sample_period_us(2000.1, DEVICE_PROFILES["ER41T"])

    def test_er21c_streaming_modes(self):
        profile = DEVICE_PROFILES["ER21C"]
        self.assertEqual(streaming_mode(500, profile), 15)
        self.assertEqual(streaming_mode(2, profile), 8)
        with self.assertRaises(ProtocolValueError):
            streaming_mode(250, profile)

    def test_er21c_rejects_erased_calibration(self):
        device = SerialResHub("COM_TEST")
        device.device_info = (
            "CH0 -> State: On  Calib: -1  Shunt: -1\n"
            "CH1 -> State: On  Calib: 368  Shunt: 1000\n"
        )
        with self.assertRaises(ProtocolValueError):
            device.validate_configuration(DEVICE_PROFILES["ER21C"])

    def test_er81c_offset_gain_format_is_accepted(self):
        # Captured from a real ER81C: it labels the values Offset/Gain instead of Calib/Shunt.
        device = SerialResHub("COM_TEST")
        device.device_info = "OK\nDevice name: ER81C\n" + "".join(
            f"CH{c} -> State: On\tOffset: 368\tGain: 1000\n" for c in range(8)
        ) + "CH8 -> State: On\tOffset: 0\tGain: 1000\n"
        device.validate_configuration(DEVICE_PROFILES["ER81C"])

    def test_er81c_rejects_erased_offset_gain(self):
        device = SerialResHub("COM_TEST")
        device.device_info = "".join(
            f"CH{c} -> State: On\tOffset: {-1 if c == 3 else 368}\tGain: 1000\n" for c in range(8)
        )
        with self.assertRaises(ProtocolValueError):
            device.validate_configuration(DEVICE_PROFILES["ER81C"])

    def test_channel_range(self):
        self.assertEqual(channel_state_command(1, True, DEVICE_PROFILES["ER21T"]), b"S1=1")
        with self.assertRaises(ProtocolValueError): channel_state_command(2, True, DEVICE_PROFILES["ER21T"])

    def test_query_channel_ranges_reads_the_r_answer(self):
        device = SerialResHub("COM_TEST")
        device.exchange = lambda text, quiet_s=0.012: (
            b"OK\r\nCH0 -> Range: 0M\xa6\xb8 - 2M\xa6\xb8\r\nCH1 -> Range: 0V - 5V\r\n"
        )
        self.assertEqual(device.query_channel_ranges(), {0: 2_000_000.0})

    def test_range_query_waits_for_the_whole_multi_line_answer(self):
        # `R` answers one line per channel, so it needs the same wide quiet window
        # as `I`: a short one can cut the list off and drop the later channels'
        # limits, which would silently disable the OL display for them.
        device = SerialResHub("COM_TEST")
        calls = []

        def record(text, quiet_s=0.012):
            calls.append((text, quiet_s))
            return b"OK"

        device.exchange = record
        device.query_channel_ranges()
        self.assertEqual(calls, [("R", 0.05)])

    def test_query_channel_ranges_survives_a_silent_device(self):
        device = SerialResHub("COM_TEST")
        device.channel_ranges = {3: 1.0}

        def boom(text, quiet_s=0.012):
            raise TimeoutError("no response")

        device.exchange = boom
        self.assertEqual(device.query_channel_ranges(), {})

    def test_analog_with_units(self):
        result = parse_analog_sample("1234.5Ω\t-2.25kΩ", 2)
        self.assertEqual(result.values, (1234.5, -2.25))
        self.assertEqual(result.units, ("Ω", "kΩ"))

    def test_utf8_payload_with_ohm_symbol(self):
        result = parse_analog_sample("12.5Ω\t99Ω".encode("utf-8"), 2)
        self.assertEqual(result.values, (12.5, 99.0))

    def test_digital_formula(self):
        result = parse_digital_sample("100\t200", [0.5, 0.25], [1000, 2000])
        self.assertEqual(result.values, (50.0, 100.0))


if __name__ == "__main__": unittest.main()
