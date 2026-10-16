import unittest

from units import (
    NAN_TEXT, OVERLOAD_TEXT, format_resistance, parse_channel_ranges, to_ohms,
)

# Exactly what a real ER81C answers to `R`: GB18030 encodes the ohm sign as
# A6 B8, and the supply pseudo channel is a voltage range.
ER81C_RANGE_ANSWER = (
    b"OK\r\n"
    + b"".join(b"CH%d -> Range: 0M\xa6\xb8 - 2M\xa6\xb8\r\n" % channel for channel in range(8))
    + b"CH8 -> Range: 0V - 5V\r\n\r\n"
)


class UnitTests(unittest.TestCase):
    def test_prefixes_convert_to_ohms(self):
        self.assertEqual(to_ohms(1.5, "kΩ"), 1500)
        self.assertEqual(to_ohms(2, "MΩ"), 2_000_000)
        self.assertEqual(to_ohms(500, "mΩ"), 0.5)
        self.assertEqual(to_ohms(12, "Ω"), 12)

    def test_format_uses_si_prefixes(self):
        self.assertEqual(format_resistance(float("nan")), NAN_TEXT)
        self.assertEqual(format_resistance(69_000), "69 kΩ")
        self.assertEqual(format_resistance(1_033_000), "1.033 MΩ")
        self.assertEqual(format_resistance(12.5), "12.5 Ω")

    def test_full_scale_reports_overload(self):
        # An open input saturates the range: the reading is not a resistance.
        self.assertEqual(format_resistance(2_001_000, 2_000_000), OVERLOAD_TEXT)
        self.assertEqual(format_resistance(-2_001_000, 2_000_000), OVERLOAD_TEXT)
        self.assertEqual(format_resistance(2_000_000, 2_000_000), OVERLOAD_TEXT)

    def test_below_full_scale_still_reports_the_value(self):
        self.assertEqual(format_resistance(1_999_000, 2_000_000), "1.999 MΩ")

    def test_unknown_full_scale_never_reports_overload(self):
        self.assertEqual(format_resistance(2_001_000, None), "2.001 MΩ")
        self.assertEqual(format_resistance(2_001_000, 0), "2.001 MΩ")

    def test_parse_ranges_from_a_real_answer(self):
        text = ER81C_RANGE_ANSWER.decode("gb18030")
        self.assertEqual(parse_channel_ranges(text), {channel: 2_000_000.0 for channel in range(8)})

    def test_parse_ranges_ignores_voltage_and_missing_data(self):
        self.assertEqual(parse_channel_ranges("CH8 -> Range: 0V - 5V"), {})
        self.assertEqual(parse_channel_ranges(""), {})
        self.assertEqual(parse_channel_ranges(None), {})

    def test_parse_ranges_reads_a_mixed_range(self):
        self.assertEqual(parse_channel_ranges("CH0 -> Range: 0Ω - 500Ω"), {0: 500.0})


if __name__ == "__main__":
    unittest.main()
