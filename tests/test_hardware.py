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

    async def write_register(self, **kwargs):
        self.writes.append(kwargs)
        return SuccessfulResponse()


class HardwareSimulationTests(unittest.TestCase):
    def test_default_mode_is_simulated_and_pressure_tracks_setpoint(self):
        async def exercise():
            controller = ModbusController()
            await controller.reconfigure(SerialSettings())
            config = DashboardConfig()
            readings = await controller.read_measurements(config.components, 10)
            self.assertEqual(controller.status, "Simulation mode")
            self.assertEqual(readings["Extrusion Pressure"], 2)
            self.assertEqual(readings["Tool Pressure"], 1.92)
            await controller.write_command(config.components[1], 10)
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
            controller._simulation = False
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
