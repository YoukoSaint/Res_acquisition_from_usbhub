import unittest

from protocol_Reshub import (
    DEVICE_PROFILES, ProtocolValueError, channel_state_command, command,
    parse_analog_sample, parse_digital_sample, sample_period_us,
)


class ProtocolTests(unittest.TestCase):
    def test_commands_have_no_terminator(self):
        self.assertEqual(command("F=U"), b"F=U")
        with self.assertRaises(ProtocolValueError): command("u\r\n")

    def test_er_maximum_rate(self):
        self.assertEqual(sample_period_us(2000, DEVICE_PROFILES["ER41T"]), 500)
        with self.assertRaises(ProtocolValueError): sample_period_us(2000.1, DEVICE_PROFILES["ER41T"])

    def test_channel_range(self):
        self.assertEqual(channel_state_command(1, True, DEVICE_PROFILES["ER21T"]), b"S1=1")
        with self.assertRaises(ProtocolValueError): channel_state_command(2, True, DEVICE_PROFILES["ER21T"])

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
