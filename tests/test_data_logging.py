import asyncio
import csv
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from inkwell_dashboard.data_logging import GCodeRunDataLogger
from inkwell_dashboard.models import PneumaticComponent
import main


class GCodeRunDataLoggerTests(unittest.TestCase):
    def test_writes_run_metadata_columns_and_sample(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "data.csv"
            started_at = datetime(2026, 12, 9, 17, 0, tzinfo=timezone.utc)
            logger = GCodeRunDataLogger(path, 100, started_at)
            logger.write_sample(25.5, 12, 31.25, None, True, False)
            logger.close()

            with path.open(encoding="utf-8", newline="") as file:
                rows = list(csv.reader(file))

            self.assertIn(
                ["# Run started at (absolute local time): 2026-12-09T17:00:00+00:00"],
                rows,
            )
            self.assertIn(
                [
                    "time (msec)",
                    "pressure setpoint (psi)",
                    "system pressure (psi)",
                    "tool pressure (psi)",
                    "vacuum select (0/1)",
                    "t0 select (0/1)",
                ],
                rows,
            )
            self.assertEqual(rows[-1], ["26", "12.0", "31.2", "", "1", "0"])

    def test_appends_a_separate_header_for_each_run(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "data.csv"
            first = GCodeRunDataLogger(path, 50)
            first.close()
            second = GCodeRunDataLogger(path, 200)
            second.close()

            contents = path.read_text(encoding="utf-8")

            self.assertEqual(contents.count("# Inkwell G-code run data"), 2)
            self.assertEqual(contents.count("time (msec),pressure setpoint (psi)"), 2)
            self.assertIn("50 ms interval", contents)
            self.assertIn("200 ms interval", contents)

    def test_rejects_unsupported_sample_interval(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            with self.assertRaisesRegex(ValueError, "50, 100, or 200"):
                GCodeRunDataLogger(Path(temporary_directory) / "data.csv", 75)

    def test_gcode_output_command_writes_immediate_sample(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "data.csv"
            capture = GCodeRunDataLogger(path, 100)
            component = PneumaticComponent(
                name="Vacuum Select",
                model="",
                role="Command",
                value_type="on/off",
                minimum=0,
                maximum=1,
                units="",
                signal_min=0,
                signal_max=1,
                device_id=2,
                pin="DO1",
                register=0,
                scale=1,
            )
            try:
                with (
                    patch.object(
                        main,
                        "config",
                        SimpleNamespace(components=[component]),
                    ),
                    patch.object(main, "active_data_logger", capture),
                    patch.object(main, "output_states", {}),
                    patch.object(main, "values", {}),
                    patch.object(main, "setpoint", 10),
                    patch.object(
                        main.hardware,
                        "write_output_state",
                        new_callable=AsyncMock,
                    ) as write_output,
                ):
                    asyncio.run(
                        main.apply_gcode(
                            "SET_PIN PIN=vacuum_select VALUE=on"
                        )
                    )

                write_output.assert_awaited_once_with(component, True)
                with path.open(encoding="utf-8", newline="") as file:
                    rows = list(csv.reader(file))
                self.assertEqual(rows[-1][1:], ["10.0", "", "", "1", ""])
            finally:
                capture.close()


if __name__ == "__main__":
    unittest.main()
