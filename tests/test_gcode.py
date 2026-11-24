import unittest

from inkwell_dashboard.gcode import parse_gcode, parse_gcode_program


class GCodeTests(unittest.TestCase):
    def test_pressure_commands_accept_s_and_p_words(self):
        self.assertEqual(parse_gcode("G1 S12.5").pressure, 12.5)
        self.assertEqual(parse_gcode("G0 P4 ; set pressure").pressure, 4)

    def test_emergency_stop_commands(self):
        self.assertEqual(parse_gcode("M112").action, "estop")
        self.assertEqual(parse_gcode("M999").action, "reset_estop")

    def test_dwell_command_uses_milliseconds(self):
        command = parse_gcode("G4 P250")
        self.assertEqual(command.action, "dwell")
        self.assertEqual(command.duration_ms, 250)

    def test_dwell_requires_one_non_negative_finite_duration(self):
        invalid_commands = (
            "G4",
            "G4 S100",
            "G4 P1 S2",
            "G4 P-1",
            f"G4 P{'9' * 400}",
        )
        for line in invalid_commands:
            with self.subTest(line=line), self.assertRaises(ValueError):
                parse_gcode(line)

    def test_invalid_or_ambiguous_pressure_command_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_gcode("G1 S2 P3")
        with self.assertRaises(ValueError):
            parse_gcode("G28")
        with self.assertRaises(ValueError):
            parse_gcode("M112 G1 S2")
        with self.assertRaises(ValueError):
            parse_gcode("G1 X2 S3")

    def test_program_accepts_up_to_five_commands_and_skips_blank_lines(self):
        commands = parse_gcode_program("G1 S1\n\nG4 P10\nG1 S3\nG1 S4\nM112")
        self.assertEqual(len(commands), 5)
        self.assertEqual(commands[0][2].pressure, 1)
        self.assertEqual(commands[1][2].action, "dwell")
        self.assertEqual(commands[-1][0], 6)
        self.assertEqual(commands[-1][2].action, "estop")

    def test_program_rejects_more_than_five_commands(self):
        with self.assertRaisesRegex(ValueError, "five"):
            parse_gcode_program("\n".join(["G1 S1"] * 6))

    def test_program_reports_invalid_command_line_before_execution(self):
        with self.assertRaisesRegex(ValueError, "Line 2"):
            parse_gcode_program("G1 S1\nG28")


if __name__ == "__main__":
    unittest.main()
