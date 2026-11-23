"""Small, intentionally limited G-code interface for pressure commands."""

from __future__ import annotations

from dataclasses import dataclass
import re


_WORD = re.compile(r"([A-Z])\s*(-?\d+(?:\.\d+)?)", re.IGNORECASE)


@dataclass(frozen=True)
class GCodeCommand:
    action: str
    pressure: float | None = None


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
    if command_letter != "G" or code not in ("0", "00", "1", "01"):
        raise ValueError("Supported commands are G0/G1 S<psi>, M112, and M999.")
    if len(words) != 2 or words[1][0] not in ("S", "P"):
        raise ValueError("G0/G1 requires exactly one S<psi> or P<psi> value.")
    return GCodeCommand("set_pressure", float(words[1][1]))
