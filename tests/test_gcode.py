import unittest

from inkwell_dashboard.gcode import parse_gcode


class GCodeTests(unittest.TestCase):
    def test_pressure_commands_accept_s_and_p_words(self):
        self.assertEqual(parse_gcode("G1 S12.5").pressure, 12.5)
        self.assertEqual(parse_gcode("G0 P4 ; set pressure").pressure, 4)

    def test_emergency_stop_commands(self):
        self.assertEqual(parse_gcode("M112").action, "estop")
        self.assertEqual(parse_gcode("M999").action, "reset_estop")

    def test_invalid_or_ambiguous_pressure_command_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_gcode("G1 S2 P3")
        with self.assertRaises(ValueError):
            parse_gcode("G28")
        with self.assertRaises(ValueError):
            parse_gcode("M112 G1 S2")
        with self.assertRaises(ValueError):
            parse_gcode("G1 X2 S3")


if __name__ == "__main__":
    unittest.main()
