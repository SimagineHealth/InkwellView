"""Small, intentionally limited G-code interface for pneumatic controls."""

from __future__ import annotations

from dataclasses import dataclass
import math
import re


_WORD = re.compile(r"([A-Z])\s*(-?\d+(?:\.\d+)?)", re.IGNORECASE)
_SET_PIN = re.compile(
    r"SET_PIN\s+PIN=([A-Z][A-Z0-9_]*)\s+VALUE=([A-Z]+|-?(?:\d+(?:\.\d*)?|\.\d+))",
    re.IGNORECASE,
)
_TOOL_PIN = re.compile(r"T([0-6])_SELECT", re.IGNORECASE)


@dataclass(frozen=True)
class GCodeCommand:
    action: str
    pressure: float | None = None
    duration_ms: float | None = None
    pin: str | None = None
    output_value: bool | None = None


def parse_gcode(line: str) -> GCodeCommand:
    normalized = line.split(";", 1)[0].strip().upper()
    if not normalized:
        raise ValueError("Enter a G-code command.")
    if normalized.startswith("SET_PIN"):
        pin_match = _SET_PIN.fullmatch(normalized)
        if pin_match is None:
            raise ValueError("SET_PIN syntax is SET_PIN PIN=<name> VALUE=<value>.")
        pin, value = pin_match.groups()
        if pin == "INK_PRESSURE":
            try:
                pressure = float(value)
            except ValueError as error:
                raise ValueError("ink_pressure VALUE must be a pressure number.") from error
            if not math.isfinite(pressure):
                raise ValueError("Pressure must be a finite number.")
            return GCodeCommand("set_pressure", pressure, pin=pin.lower())

        if pin == "VACUUM_SELECT" or _TOOL_PIN.fullmatch(pin):
            if value not in ("ON", "OFF"):
                raise ValueError("Selector SET_PIN VALUE must be on or off.")
            return GCodeCommand(
                "set_output",
                pin=pin.lower(),
                output_value=value == "ON",
            )
        raise ValueError(
            "SET_PIN only supports ink_pressure, vacuum_select, and t0_select through t6_select."
        )
    words = _WORD.findall(normalized)
    if not words or "".join(letter + value for letter, value in words) != re.sub(r"\s+", "", normalized):
        raise ValueError("Unsupported G-code syntax.")
    commands = [(letter, value) for letter, value in words if letter in ("G", "M")]
    if len(commands) != 1:
        raise ValueError("Enter exactly one G-code command per line.")
    command_letter, code = commands[0]
    if words[0] != (command_letter, code):
        raise ValueError("The G-code command must come before its parameters.")
    if code == "112" and command_letter == "M" and len(words) == 1:
        return GCodeCommand("estop")
    if code == "999" and command_letter == "M" and len(words) == 1:
        return GCodeCommand("reset_estop")
    if command_letter == "G" and code == "4":
        if len(words) != 2 or words[1][0] != "P":
            raise ValueError("G4 requires exactly one P<duration_ms> value.")
        duration_ms = float(words[1][1])
        if not math.isfinite(duration_ms) or duration_ms < 0:
            raise ValueError("G4 dwell duration must be a finite, non-negative number of milliseconds.")
        return GCodeCommand("dwell", duration_ms=duration_ms)
    raise ValueError(
        "Supported commands are SET_PIN for ink_pressure, vacuum_select, "
        "and t0_select through t6_select, G4 P<milliseconds>, M112, and M999."
    )


def parse_gcode_program(program: str) -> list[tuple[int, str, GCodeCommand]]:
    lines = [
        (line_number, line.strip())
        for line_number, line in enumerate(program.splitlines(), start=1)
        if line.strip()
    ]
    if not lines:
        raise ValueError("Enter at least one G-code command.")
    if len(lines) > 20:
        raise ValueError("Enter no more than twenty G-code commands.")

    commands = []
    for line_number, line in lines:
        try:
            command = parse_gcode(line)
        except ValueError as error:
            raise ValueError(f"Line {line_number}: {error}") from error
        commands.append((line_number, line, command))
    return commands
