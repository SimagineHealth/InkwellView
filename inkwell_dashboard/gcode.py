"""Small, intentionally limited G-code interface for pressure commands."""

from __future__ import annotations

from dataclasses import dataclass
import math
import re


_WORD = re.compile(r"([A-Z])\s*(-?\d+(?:\.\d+)?)", re.IGNORECASE)


@dataclass(frozen=True)
class GCodeCommand:
    action: str
    pressure: float | None = None
    duration_ms: float | None = None


def parse_gcode(line: str) -> GCodeCommand:
    normalized = line.split(";", 1)[0].strip().upper()
    if not normalized:
        raise ValueError("Enter a G-code command.")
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
    if command_letter != "G" or code not in ("0", "00", "1", "01"):
        raise ValueError("Supported commands are G0/G1 S<psi>, G4 P<milliseconds>, M112, and M999.")
    if len(words) != 2 or words[1][0] not in ("S", "P"):
        raise ValueError("G0/G1 requires exactly one S<psi> or P<psi> value.")
    return GCodeCommand("set_pressure", float(words[1][1]))


def parse_gcode_program(program: str) -> list[tuple[int, str, GCodeCommand]]:
    lines = [
        (line_number, line.strip())
        for line_number, line in enumerate(program.splitlines(), start=1)
        if line.strip()
    ]
    if not lines:
        raise ValueError("Enter at least one G-code command.")
    if len(lines) > 5:
        raise ValueError("Enter no more than five G-code commands.")

    commands = []
    for line_number, line in lines:
        try:
            command = parse_gcode(line)
        except ValueError as error:
            raise ValueError(f"Line {line_number}: {error}") from error
        commands.append((line_number, line, command))
    return commands
