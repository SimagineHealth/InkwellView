"""Asynchronous Modbus access for pneumatic components."""

from __future__ import annotations

import asyncio
import logging

from pymodbus.client import AsyncModbusSerialClient

from .models import PneumaticComponent, SerialSettings

TRACE_LEVEL = 5
logging.addLevelName(TRACE_LEVEL, "TRACE")

logger = logging.getLogger(__name__)
modbus_frame_logger = logging.getLogger(f"{__name__}.modbus_frames")
modbus_frame_logger.setLevel(TRACE_LEVEL)


def trace_modbus_packet(sending: bool, packet: bytes) -> bytes:
    direction = "TX" if sending else "RX"
    modbus_frame_logger.log(
        TRACE_LEVEL, "Modbus %s raw frame: %s", direction, packet.hex(" ").upper()
    )
    return packet


class ModbusController:
    def __init__(self) -> None:
        self._client: AsyncModbusSerialClient | None = None
        self._port = ""
        self._outputs_inhibited = False
        self._io_lock = asyncio.Lock()
        self.signal_values: dict[str, float] = {}
        self.status = "Not connected"

    @property
    def connected(self) -> bool:
        return self._client is not None and self._client.connected

    async def connect(self, settings: SerialSettings) -> None:
        settings.validate()
        if not settings.port.strip():
            raise ValueError("Select a serial port before connecting.")
        await self.close()
        self.status = f"Connecting to {settings.port}"
        client = AsyncModbusSerialClient(
            port=settings.port,
            baudrate=settings.baudrate,
            bytesize=settings.bytesize,
            parity=settings.parity,
            stopbits=settings.stopbits,
            timeout=settings.timeout,
            trace_packet=trace_modbus_packet,
        )
        try:
            if not await client.connect():
                raise ConnectionError(f"Unable to connect to {settings.port}")
        except Exception as error:
            await client.close()
            self.status = f"Connection failed on {settings.port}"
            logger.exception("Could not open Modbus serial port %s", settings.port)
            raise
        self._client = client
        self._port = settings.port
        self.status = f"Connected to {settings.port}"

    async def close(self) -> None:
        async with self._io_lock:
            client = self._client
            self._client = None
            self._port = ""
            self.signal_values.clear()
            if client is not None:
                await client.close()
            self.status = "Not connected"

    async def read_measurements(
        self, components: list[PneumaticComponent]
    ) -> dict[str, float]:
        readings: dict[str, float] = {}
        signal_values: dict[str, float] = {}
        async with self._io_lock:
            client = self._client
            if client is None:
                raise ConnectionError("Modbus hardware is not connected.")
            analog_components: dict[int, list[PneumaticComponent]] = {}
            for component in components:
                if component.role != "Measurement":
                    continue
                if component.value_type == "on/off":
                    response = await client.read_discrete_inputs(
                        address=component.register, count=1, device_id=component.device_id
                    )
                    self._check_response(response, component.name)
                    signal_value = float(response.bits[0])
                    value = component.signal_to_value(signal_value)
                else:
                    analog_components.setdefault(component.device_id, []).append(
                        component
                    )
                    continue
                readings[component.name] = value
                signal_values[component.name] = signal_value

            for device_id, device_components in analog_components.items():
                ordered = sorted(device_components, key=lambda item: item.register)
                groups: list[list[PneumaticComponent]] = []
                for component in ordered:
                    if (
                        not groups
                        or component.register > groups[-1][-1].register + 1
                        or component.register - groups[-1][0].register >= 125
                    ):
                        groups.append([component])
                    else:
                        groups[-1].append(component)

                for group in groups:
                    start_address = group[0].register
                    end_address = group[-1].register
                    response = await client.read_input_registers(
                        address=start_address,
                        count=end_address - start_address + 1,
                        device_id=device_id,
                    )
                    self._check_response(
                        response, ", ".join(item.name for item in group)
                    )
                    for component in group:
                        raw_value = response.registers[
                            component.register - start_address
                        ]
                        signal_value = raw_value * component.scale
                        readings[component.name] = component.signal_to_value(
                            signal_value
                        )
                        signal_values[component.name] = signal_value
        self.signal_values = signal_values
        self.status = f"Connected to {self._port}"
        return readings

    async def write_command(self, component: PneumaticComponent, value: float) -> None:
        if component.role != "Command":
            raise ValueError(f"{component.name} is not a command component.")
        if not component.minimum <= value <= component.maximum:
            raise ValueError(
                f"{component.name} must be between {component.minimum:g} and "
                f"{component.maximum:g} {component.units}."
            )
        async with self._io_lock:
            if self._outputs_inhibited:
                raise RuntimeError("Software emergency stop is active; clear it with M999.")
            await self._write_command_locked(component, value)

    async def write_output_state(
        self, component: PneumaticComponent, enabled: bool
    ) -> None:
        if component.role != "Command" or component.value_type != "on/off":
            raise ValueError(f"{component.name} is not an on/off command component.")
        async with self._io_lock:
            if self._outputs_inhibited:
                raise RuntimeError("Software emergency stop is active; clear it with M999.")
            await self._write_output_state_locked(component, enabled)

    async def emergency_stop(self, pressure_component: PneumaticComponent) -> None:
        self._outputs_inhibited = True
        async with self._io_lock:
            await self._write_command_locked(pressure_component, 0)

    async def clear_emergency_stop(self) -> None:
        async with self._io_lock:
            self._outputs_inhibited = False

    async def _write_command_locked(
        self, component: PneumaticComponent, value: float
    ) -> None:
        if component.role != "Command":
            raise ValueError(f"{component.name} is not a command component.")
        client = self._client
        if client is None:
            raise ConnectionError("Modbus hardware is not connected.")
        try:
            if component.value_type == "on/off":
                response = await client.write_coil(
                    address=component.register,
                    value=bool(value),
                    device_id=component.device_id,
                )
            else:
                signal_value = component.value_to_signal(value)
                raw_value = round(signal_value / component.scale)
                if not 0 <= raw_value <= 65535:
                    raise ValueError("Scaled command does not fit in a Modbus register.")
                response = await client.write_register(
                    address=component.register,
                    value=raw_value,
                    device_id=component.device_id,
                )
            self._check_response(response, component.name)
        except ValueError:
            raise
        except Exception as error:
            self.status = f"Command error: {error}"
            logger.exception("Modbus command failed for %s", component.name)
            raise IOError(f"Modbus command failed for {component.name}: {error}") from error

    async def _write_output_state_locked(
        self, component: PneumaticComponent, enabled: bool
    ) -> None:
        client = self._client
        if client is None:
            raise ConnectionError("Modbus hardware is not connected.")
        try:
            response = await client.write_coils(
                address=component.register,
                values=[enabled],
                device_id=component.device_id,
            )
            self._check_response(response, component.name)
        except ValueError:
            raise
        except Exception as error:
            self.status = f"Command error: {error}"
            logger.exception("Modbus output command failed for %s", component.name)
            raise IOError(f"Modbus output command failed for {component.name}: {error}") from error

    @staticmethod
    def _check_response(response: object, component_name: str) -> None:
        if response is None or response.isError():
            raise IOError(f"Modbus error while accessing {component_name}.")
