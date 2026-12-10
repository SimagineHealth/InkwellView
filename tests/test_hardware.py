import asyncio
import unittest
from unittest.mock import patch

from inkwell_dashboard.hardware import ModbusController, TRACE_LEVEL
from inkwell_dashboard.models import (
    DashboardConfig,
    PneumaticComponent,
    SerialSettings,
)


class SuccessfulResponse:
    def isError(self):
        return False


class RegisterResponse(SuccessfulResponse):
    def __init__(self, values):
        self.registers = values


class FakeModbusClient:
    def __init__(self):
        self.writes = []
        self.input_reads = []
        self.connected = False
        self.register_value = 3000
        self.input_register_values = {}

    async def connect(self):
        self.connected = True
        return True

    async def close(self):
        self.connected = False

    async def write_register(self, **kwargs):
        self.writes.append(kwargs)
        return SuccessfulResponse()

    async def write_coils(self, **kwargs):
        self.writes.append(kwargs)
        return SuccessfulResponse()

    async def read_input_registers(self, **kwargs):
        self.input_reads.append(kwargs)
        start_address = kwargs["address"]
        values = [
            self.input_register_values.get(
                start_address + offset, self.register_value
            )
            for offset in range(kwargs["count"])
        ]
        return RegisterResponse(values)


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

    def test_measurement_scales_register_then_maps_signal_to_value_range(self):
        async def exercise():
            controller = ModbusController()
            client = FakeModbusClient()
            client.connected = True
            controller._client = client
            component = DashboardConfig().components[0]

            for raw_register, expected_value in (
                (1000, 0),
                (3000, 35),
                (5000, 70),
            ):
                client.register_value = raw_register
                readings = await controller.read_measurements([component])
                self.assertEqual(readings[component.name], expected_value)
                self.assertEqual(
                    controller.signal_values[component.name],
                    raw_register * component.scale,
                )

        asyncio.run(exercise())

    def test_contiguous_analog_inputs_on_device_one_use_one_modbus_read(self):
        async def exercise():
            controller = ModbusController()
            client = FakeModbusClient()
            client.connected = True
            client.input_register_values = {0: 3000, 1: 4000}
            controller._client = client
            components = DashboardConfig().components
            system_component = components[0]
            tool_component = components[2]

            readings = await controller.read_measurements(components)

            self.assertEqual(
                client.input_reads,
                [{"address": 0, "count": 2, "device_id": 1}],
            )
            self.assertEqual(
                readings[system_component.name],
                system_component.signal_to_value(3.0),
            )
            self.assertEqual(
                readings[tool_component.name],
                tool_component.signal_to_value(4.0),
            )
            self.assertEqual(
                controller.signal_values,
                {system_component.name: 3.0, tool_component.name: 4.0},
            )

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

    def test_raw_modbus_packets_are_logged_at_trace_level(self):
        async def exercise():
            controller = ModbusController()
            client = FakeModbusClient()
            with patch(
                "inkwell_dashboard.hardware.AsyncModbusSerialClient",
                return_value=client,
            ) as client_factory:
                await controller.connect(SerialSettings(port="COM_TEST"))

            trace_packet = client_factory.call_args.kwargs["trace_packet"]
            packet = b"\x01\x03\x00\x00"
            with self.assertLogs(
                "inkwell_dashboard.hardware.modbus_frames",
                level=TRACE_LEVEL,
            ) as captured:
                self.assertEqual(trace_packet(True, packet), packet)

            self.assertIn("TRACE", captured.output[0])
            self.assertIn("Modbus TX raw frame: 01 03 00 00", captured.output[0])
            await controller.close()

        asyncio.run(exercise())

    def test_command_value_outside_component_range_is_rejected(self):
        async def exercise():
            controller = ModbusController()
            component = DashboardConfig().components[1]
            with self.assertRaisesRegex(ValueError, "between 0 and 40"):
                await controller.write_command(component, 41)

        asyncio.run(exercise())

    def test_analog_command_maps_value_range_to_scaled_signal_register(self):
        async def exercise():
            controller = ModbusController()
            client = FakeModbusClient()
            client.connected = True
            controller._client = client
            component = DashboardConfig().components[1]

            for value, expected_register in ((0, 0), (20, 2500), (40, 5000)):
                await controller.write_command(component, value)
                self.assertEqual(client.writes[-1]["value"], expected_register)

        asyncio.run(exercise())

    def test_emergency_stop_commands_zero_and_inhibits_outputs_until_reset(self):
        async def exercise():
            controller = ModbusController()
            client = FakeModbusClient()
            controller._client = client
            client.connected = True
            component = DashboardConfig().components[1]

            await controller.emergency_stop(component)
            self.assertEqual(client.writes[0]["value"], 0)
            with self.assertRaisesRegex(RuntimeError, "emergency stop is active"):
                await controller.write_command(component, 10)
            self.assertEqual(len(client.writes), 1)

            await controller.clear_emergency_stop()
            await controller.write_command(component, 10)
            self.assertEqual(client.writes[1]["value"], 1250)

        asyncio.run(exercise())

    def test_output_state_changes_only_the_requested_device_two_coil(self):
        async def exercise():
            controller = ModbusController()
            client = FakeModbusClient()
            client.connected = True
            controller._client = client
            vacuum, tool = [
                PneumaticComponent(
                    name=name,
                    model="",
                    role="Command",
                    value_type="on/off",
                    minimum=0,
                    maximum=1,
                    units="",
                    signal_min=0,
                    signal_max=1,
                    device_id=2,
                    pin=pin,
                    register=register,
                    scale=1,
                )
                for name, pin, register in (
                    ("Vacuum Select", "DO1", 0),
                    ("Tool Select T0", "DO2", 1),
                )
            ]

            await controller.write_output_state(vacuum, True)
            await controller.write_output_state(tool, False)

            self.assertEqual(len(client.writes), 2)
            self.assertEqual(
                client.writes[0],
                {"address": 0, "values": [True], "device_id": 2},
            )
            self.assertEqual(
                client.writes[1],
                {"address": 1, "values": [False], "device_id": 2},
            )

        asyncio.run(exercise())

    def test_output_selection_is_blocked_by_emergency_stop(self):
        async def exercise():
            controller = ModbusController()
            client = FakeModbusClient()
            client.connected = True
            controller._client = client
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
            await controller.emergency_stop(DashboardConfig().components[1])

            with self.assertRaisesRegex(RuntimeError, "emergency stop is active"):
                await controller.write_output_state(component, True)
            self.assertEqual(len(client.writes), 1)

        asyncio.run(exercise())


if __name__ == "__main__":
    unittest.main()
