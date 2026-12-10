"""CSV logging for G-code run telemetry."""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
import time
from typing import TextIO


_COLUMNS = (
    "time (msec)",
    "pressure setpoint (psi)",
    "system pressure (psi)",
    "tool pressure (psi)",
    "vacuum select (0/1)",
    "t0 select (0/1)",
)
_SAMPLE_INTERVALS_MS = (50, 100, 200)


class GCodeRunDataLogger:
    def __init__(
        self,
        path: Path,
        sample_interval_ms: int,
        started_at: datetime | None = None,
    ) -> None:
        if sample_interval_ms not in _SAMPLE_INTERVALS_MS:
            raise ValueError("Sample interval must be 50, 100, or 200 milliseconds.")

        path.parent.mkdir(parents=True, exist_ok=True)
        has_previous_data = path.exists() and path.stat().st_size > 0
        with path.open("a", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            if has_previous_data:
                file.write("\n")
            start_time = started_at or datetime.now().astimezone()
            writer.writerow(["# Inkwell G-code run data"])
            writer.writerow(
                [f"# Run started at (absolute local time): {start_time.isoformat()}"]
            )
            writer.writerow(
                [
                    "# Time is relative to G-code execution start; samples are "
                    f"recorded after polling completes ({sample_interval_ms} ms interval)."
                ]
            )
            writer.writerow(
                ["# Blank pressure/output fields mean unavailable or not yet commanded."]
            )
            writer.writerow(_COLUMNS)
            file.flush()
        self._file: TextIO = path.open("a", encoding="utf-8", newline="")
        self._writer = csv.writer(self._file)
        self.sample_interval_ms = sample_interval_ms
        self._started_monotonic = time.monotonic()

    def elapsed_ms(self) -> float:
        return (time.monotonic() - self._started_monotonic) * 1000

    def write_sample(
        self,
        elapsed_ms: float,
        pressure_setpoint: float,
        system_pressure: float | None,
        tool_pressure: float | None,
        vacuum_select: bool | None,
        t0_select: bool | None,
    ) -> None:
        self._writer.writerow(
            [
                f"{elapsed_ms:.0f}",
                f"{pressure_setpoint:.1f}",
                self._format_pressure(system_pressure),
                self._format_pressure(tool_pressure),
                self._format_output(vacuum_select),
                self._format_output(t0_select),
            ]
        )
        self._file.flush()

    def close(self) -> None:
        self._file.close()

    @staticmethod
    def _format_pressure(value: float | None) -> str:
        return "" if value is None else f"{value:.1f}"

    @staticmethod
    def _format_output(value: bool | None) -> str:
        return "" if value is None else str(int(value))
