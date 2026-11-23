"""Asynchronous Modbus access for pneumatic components."""

from __future__ import annotations

import asyncio
import logging

from pymodbus.client import AsyncModbusSerialClient

from .models import PneumaticComponent, SerialSettings

logger = logging.getLogger(__name__)


class ModbusController:
    def __init__(self) -> None:
        self._client: AsyncModbusSerialClient | None = None
        self._port = ""
        self._simulation = True
        self._outputs_inhibited = False
        self._io_lock = asyncio.Lock()
        self.simulated_pressure = 0.0
        self.status = "Simulation mode"

    @property
    def connected(self) -> bool:
        return self._client is not None and self._client.connected

    async def reconfigure(self, settings: SerialSettings) -> None:
        await self.close()
        settings.validate()
        self._simulation = not settings.enabled
        if not settings.enabled:
            self.status = "Simulation mode"
            return
        client = AsyncModbusSerialClient(
            port=settings.port,
            baudrate=settings.baudrate,
            bytesize=settings.bytesize,
            parity=settings.parity,
            stopbits=settings.stopbits,
            timeout=settings.timeout,
        )
        try:
            if not await client.connect():
                await client.close()
                self.status = f"Unable to connect to {settings.port}"
                raise ConnectionError(self.status)
        except Exception:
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
            if client is not None:
                await client.close()

    async def read_measurements(
        self, components: list[PneumaticComponent], setpoint: float
    ) -> dict[str, float]:
        readings: dict[str, float] = {}
        async with self._io_lock:
            client = self._client
            if client is None:
                if not self._simulation:
                    raise ConnectionError("Modbus hardware is enabled but not connected.")
                self.simulated_pressure += (setpoint - self.simulated_pressure) * 0.2
                measurements = [c for c in components if c.role == "Measurement"]
                return {
                    component.name: self.simulated_pressure * (1 if index == 0 else 0.96)
                    for index, component in enumerate(measurements)
                }
            for component in components:
                if component.role != "Measurement":
                    continue
                if component.value_type == "on/off":
                    response = await client.read_discrete_inputs(
                        address=component.register, count=1, device_id=component.device_id
                    )
                    self._check_response(response, component.name)
                    readings[component.name] = float(response.bits[0])
                else:
                    response = await client.read_input_registers(
                        address=component.register, count=1, device_id=component.device_id
                    )
                    self._check_response(response, component.name)
                    readings[component.name] = response.registers[0] * component.scale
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
        if client is None and self._simulation:
            return
        if client is None:
            raise ConnectionError("Modbus hardware is enabled but not connected.")
        try:
            if component.value_type == "on/off":
                response = await client.write_coil(
                    address=component.register,
                    value=bool(value),
                    device_id=component.device_id,
                )
            else:
                raw_value = round(value / component.scale)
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

    @staticmethod
    def _check_response(response: object, component_name: str) -> None:
        if response is None or response.isError():
            raise IOError(f"Modbus error while accessing {component_name}.")
