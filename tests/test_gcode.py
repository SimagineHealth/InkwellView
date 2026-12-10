import unittest

from inkwell_dashboard.gcode import parse_gcode, parse_gcode_program


class GCodeTests(unittest.TestCase):
    def test_set_pin_command_sets_pressure(self):
        command = parse_gcode("SET_PIN PIN=ink_pressure VALUE=12.5")
        self.assertEqual(command.action, "set_pressure")
        self.assertEqual(command.pressure, 12.5)
        self.assertEqual(
            parse_gcode("set_pin pin=INK_PRESSURE value=4 ; set pressure").pressure,
            4,
        )

    def test_set_pin_rejects_other_pins_and_invalid_values(self):
        for line in (
            "SET_PIN PIN=other VALUE=12",
            "SET_PIN PIN=ink_pressure",
            "SET_PIN PIN=ink_pressure VALUE=nan",
            "SET_PIN PIN=t0_select VALUE=1",
        ):
            with self.subTest(line=line), self.assertRaises(ValueError):
                parse_gcode(line)

    def test_output_set_pin_commands_allow_independent_on_off_values(self):
        vacuum = parse_gcode("SET_PIN PIN=vacuum_select VALUE=on")
        tool_on = parse_gcode("SET_PIN PIN=t0_select VALUE=ON")
        tool_off = parse_gcode("SET_PIN PIN=t6_select VALUE=off")

        self.assertEqual((vacuum.action, vacuum.pin, vacuum.output_value),
                         ("set_output", "vacuum_select", True))
        self.assertEqual((tool_on.pin, tool_on.output_value), ("t0_select", True))
        self.assertEqual((tool_off.pin, tool_off.output_value), ("t6_select", False))

    def test_legacy_selector_commands_are_rejected(self):
        for line in ("VACUUM_SELECT", "T0", "T7"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                parse_gcode(line)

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
            parse_gcode("G28")
        with self.assertRaises(ValueError):
            parse_gcode("M112 G1 S2")

    def test_program_accepts_up_to_twenty_commands_and_skips_blank_lines(self):
        commands = parse_gcode_program(
            "SET_PIN PIN=ink_pressure VALUE=1\n\nG4 P10\n"
            + "\n".join(
                f"SET_PIN PIN=t{index}_select VALUE=on" for index in range(7)
            )
            + "\n"
            + "\n".join(
                "SET_PIN PIN=ink_pressure VALUE=1" for _ in range(10)
            )
            + "\nM112"
        )
        self.assertEqual(len(commands), 20)
        self.assertEqual(commands[0][2].pressure, 1)
        self.assertEqual(commands[1][2].action, "dwell")
        self.assertEqual(commands[-1][0], 21)
        self.assertEqual(commands[-1][2].action, "estop")

    def test_program_rejects_more_than_twenty_commands(self):
        with self.assertRaisesRegex(ValueError, "twenty"):
            parse_gcode_program(
                "\n".join(["SET_PIN PIN=ink_pressure VALUE=1"] * 21)
            )

    def test_program_reports_invalid_command_line_before_execution(self):
        with self.assertRaisesRegex(ValueError, "Line 2"):
            parse_gcode_program("SET_PIN PIN=ink_pressure VALUE=1\nG28")

    def test_legacy_motion_pressure_commands_are_rejected(self):
        for line in ("G0 S12", "G1 S12"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                parse_gcode(line)


if __name__ == "__main__":
    unittest.main()
