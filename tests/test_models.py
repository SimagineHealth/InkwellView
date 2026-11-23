import tempfile
import unittest
from pathlib import Path

from inkwell_dashboard.models import DashboardConfig, SerialSettings


class ConfigurationTests(unittest.TestCase):
    def test_defaults_match_dashboard_components(self):
        config = DashboardConfig()
        self.assertEqual(len(config.components), 3)
        config.validate()

    def test_enabled_serial_requires_port(self):
        with self.assertRaisesRegex(ValueError, "Select a serial port"):
            SerialSettings(enabled=True).validate()

    def test_config_round_trips(self):
        config = DashboardConfig()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            config.save(path)
            restored = DashboardConfig.load(path)
        self.assertEqual(config, restored)


if __name__ == "__main__":
    unittest.main()
