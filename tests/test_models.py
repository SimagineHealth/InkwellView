from dataclasses import asdict
import json
import tempfile
import unittest
from pathlib import Path

from inkwell_dashboard.models import DashboardConfig, SerialSettings


class ConfigurationTests(unittest.TestCase):
    def test_defaults_match_dashboard_components(self):
        config = DashboardConfig()
        self.assertEqual(len(config.components), 3)
        config.validate()

    def test_config_round_trips(self):
        config = DashboardConfig(poll_rate_ms=500, show_signal_readouts=True)
        config.components[0].allow_delete = False
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            config.save(path)
            restored = DashboardConfig.load(path)
        self.assertEqual(config, restored)

    def test_poll_rate_must_be_at_least_100_milliseconds(self):
        with self.assertRaisesRegex(ValueError, "Poll rate"):
            DashboardConfig(poll_rate_ms=0).validate()

    def test_legacy_serial_enabled_flag_is_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            legacy_components = [
                asdict(component) for component in DashboardConfig().components
            ]
            for component in legacy_components:
                component.pop("signal_units")
                component.pop("allow_delete")
            legacy_components[0]["value_type"] = "on/off"
            path.write_text(
                json.dumps(
                    {
                        "serial": {"port": "COM3", "enabled": True},
                        "components": legacy_components,
                    }
                ),
                encoding="utf-8",
            )
            config = DashboardConfig.load(path)

        self.assertEqual(config.serial.port, "COM3")
        self.assertFalse(hasattr(config.serial, "enabled"))
        self.assertEqual(config.components[0].signal_units, "")
        self.assertEqual(config.components[1].signal_units, "V")
        self.assertTrue(config.components[0].allow_delete)


if __name__ == "__main__":
    unittest.main()
