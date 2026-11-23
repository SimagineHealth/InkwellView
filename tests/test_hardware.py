import asyncio
import unittest
from unittest.mock import patch

from inkwell_dashboard.hardware import ModbusController
from inkwell_dashboard.models import DashboardConfig, SerialSettings


class SuccessfulResponse:
    def isError(self):
        return False


class FakeModbusClient:
    def __init__(self):
        self.writes = []
        self.connected = False

    async def connect(self):
        self.connected = True
        return True

    async def close(self):
        self.connected = False

    async def write_register(self, **kwargs):
        self.writes.append(kwargs)
        return SuccessfulResponse()


class HardwareConnectionTests(unittest.TestCase):
    def test_starts_disconnected_and_data_and_commands_require_connection(self):
        async def exercise():
            controller = ModbusController()
            config = DashboardConfig()
            self.assertFalse(controller.connected)
            self.assertEqual(controller.status, "Not connected")
            with self.assertRaisesRegex(ConnectionError, "not connected"):
                await controller.read_measurements(config.components)
            with self.assertRaisesRegex(ConnectionError, "not connected"):
                await controller.write_command(config.components[1], 10)

        asyncio.run(exercise())

    def test_connect_opens_client_only_when_requested(self):
        async def exercise():
            controller = ModbusController()
            client = FakeModbusClient()
            with patch(
                "inkwell_dashboard.hardware.AsyncModbusSerialClient",
                return_value=client,
            ) as client_factory:
                await controller.connect(SerialSettings(port="COM_TEST"))

            client_factory.assert_called_once()
            self.assertTrue(controller.connected)
            self.assertEqual(controller.status, "Connected to COM_TEST")
            await controller.close()

        asyncio.run(exercise())

    def test_command_value_outside_component_range_is_rejected(self):
        async def exercise():
            controller = ModbusController()
            component = DashboardConfig().components[1]
            with self.assertRaisesRegex(ValueError, "between 0 and 40"):
                await controller.write_command(component, 41)

        asyncio.run(exercise())

    def test_emergency_stop_commands_zero_and_inhibits_outputs_until_reset(self):
        async def exercise():
            controller = ModbusController()
            client = FakeModbusClient()
            controller._client = client
            client.connected = True
            component = DashboardConfig().components[1]
            component.minimum = 1

            await controller.emergency_stop(component)
            self.assertEqual(client.writes[0]["value"], 0)
            with self.assertRaisesRegex(RuntimeError, "emergency stop is active"):
                await controller.write_command(component, 10)
            self.assertEqual(len(client.writes), 1)

            await controller.clear_emergency_stop()
            await controller.write_command(component, 10)
            self.assertEqual(client.writes[1]["value"], 10000)

        asyncio.run(exercise())


if __name__ == "__main__":
    unittest.main()
