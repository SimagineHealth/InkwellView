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
        config = DashboardConfig()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            config.save(path)
            restored = DashboardConfig.load(path)
        self.assertEqual(config, restored)

    def test_legacy_serial_enabled_flag_is_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(
                json.dumps({"serial": {"port": "COM3", "enabled": True}}),
                encoding="utf-8",
            )
            config = DashboardConfig.load(path)

        self.assertEqual(config.serial.port, "COM3")
        self.assertFalse(hasattr(config.serial, "enabled"))


if __name__ == "__main__":
    unittest.main()
