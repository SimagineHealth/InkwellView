"""Configuration models and defaults for the Inkwell dashboard."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
from pathlib import Path
import json
import os
from typing import Any


@dataclass
class SerialSettings:
    port: str = ""
    baudrate: int = 9600
    bytesize: int = 8
    parity: str = "N"
    stopbits: float = 1
    timeout: float = 1.0

    def validate(self) -> None:
        if self.baudrate <= 0:
            raise ValueError("Baud rate must be greater than zero.")
        if self.bytesize not in (5, 6, 7, 8):
            raise ValueError("Data bits must be 5, 6, 7, or 8.")
        if self.parity not in ("N", "E", "O"):
            raise ValueError("Parity must be N, E, or O.")
        if self.stopbits not in (1, 1.5, 2):
            raise ValueError("Stop bits must be 1, 1.5, or 2.")
        if self.timeout <= 0:
            raise ValueError("Timeout must be greater than zero.")
        if not math.isfinite(self.timeout):
            raise ValueError("Timeout must be a finite value.")


@dataclass
class PneumaticComponent:
    name: str
    model: str
    role: str
    value_type: str
    minimum: float
    maximum: float
    units: str
    signal_min: float
    signal_max: float
    device_id: int
    pin: str
    register: int
    scale: float
    signal_units: str = ""
    allow_delete: bool = True

    def signal_to_value(self, signal_value: float) -> float:
        signal_range = self.signal_max - self.signal_min
        value_range = self.maximum - self.minimum
        return self.minimum + (signal_value - self.signal_min) * value_range / signal_range

    def value_to_signal(self, value: float) -> float:
        signal_range = self.signal_max - self.signal_min
        value_range = self.maximum - self.minimum
        return self.signal_min + (value - self.minimum) * signal_range / value_range

    def validate(self) -> None:
        if not self.name.strip():
            raise ValueError("Component name is required.")
        if self.role not in ("Command", "Measurement"):
            raise ValueError("Component role must be Command or Measurement.")
        if self.value_type not in ("analog", "on/off"):
            raise ValueError("Value type must be analog or on/off.")
        if self.minimum >= self.maximum:
            raise ValueError("Component minimum must be less than its maximum.")
        if self.signal_min >= self.signal_max:
            raise ValueError("Signal minimum must be less than its maximum.")
        if not math.isfinite(self.device_id) or int(self.device_id) != self.device_id:
            raise ValueError("Modbus device ID must be an integer.")
        if not math.isfinite(self.register) or int(self.register) != self.register:
            raise ValueError("Register address must be an integer.")
        if not 1 <= self.device_id <= 247:
            raise ValueError("Modbus device ID must be between 1 and 247.")
        if not 0 <= self.register <= 65535:
            raise ValueError("Register address must be between 0 and 65535.")
        if self.scale <= 0:
            raise ValueError("Scale must be greater than zero.")
        if not isinstance(self.allow_delete, bool):
            raise ValueError("Component allow_delete setting must be true or false.")
        numeric_values = (
            self.minimum,
            self.maximum,
            self.signal_min,
            self.signal_max,
            self.scale,
        )
        if not all(math.isfinite(value) for value in numeric_values):
            raise ValueError("Component numeric settings must be finite values.")


def default_components() -> list[PneumaticComponent]:
    return [
        PneumaticComponent(
            name="Extrusion Pressure",
            model="SMC ITV 1031-21",
            role="Measurement",
            value_type="analog",
            minimum=0,
            maximum=70,
            units="psi",
            signal_min=1,
            signal_max=5,
            device_id=1,
            pin="AI1+",
            register=0,
            scale=0.001,
            signal_units="V",
        ),
        PneumaticComponent(
            name="Extrusion Pressure Setpoint",
            model="SMC ITV 1031-21",
            role="Command",
            value_type="analog",
            minimum=0,
            maximum=40,
            units="psi",
            signal_min=0,
            signal_max=5,
            device_id=3,
            pin="AO1",
            register=0,
            scale=0.001,
            signal_units="V",
        ),
        PneumaticComponent(
            name="Tool Pressure",
            model="SMC ISE30A",
            role="Measurement",
            value_type="analog",
            minimum=-14.5,
            maximum=145,
            units="psi",
            signal_min=0.6,
            signal_max=5,
            device_id=1,
            pin="AO1",
            register=1,
            scale=0.001,
            signal_units="V",
        ),
    ]


@dataclass
class DashboardConfig:
    serial: SerialSettings = field(default_factory=SerialSettings)
    components: list[PneumaticComponent] = field(default_factory=default_components)
    poll_rate_ms: int = 1000
    show_signal_readouts: bool = False

    def validate(self) -> None:
        self.serial.validate()
        if (
            isinstance(self.poll_rate_ms, bool)
            or not isinstance(self.poll_rate_ms, (int, float))
            or not math.isfinite(self.poll_rate_ms)
            or not float(self.poll_rate_ms).is_integer()
            or self.poll_rate_ms < 100
        ):
            raise ValueError("Poll rate must be an integer of at least 100 milliseconds.")
        if not isinstance(self.show_signal_readouts, bool):
            raise ValueError("Signal readout setting must be enabled or disabled.")
        for component in self.components:
            component.validate()
        commands = [
            c for c in self.components
            if c.role == "Command" and c.value_type == "analog"
        ]
        if not commands:
            raise ValueError("At least one analog command component is required.")

    @classmethod
    def load(cls, path: Path) -> "DashboardConfig":
        if not path.exists():
            return cls()
        payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        serial_settings = payload.get("serial", {}).copy()
        serial_settings.pop("enabled", None)
        serial = SerialSettings(**serial_settings)
        components = []
        for item in payload.get(
            "components", [asdict(c) for c in default_components()]
        ):
            component_settings = item.copy()
            component_settings.setdefault(
                "signal_units",
                "V" if component_settings.get("value_type") == "analog" else "",
            )
            components.append(PneumaticComponent(**component_settings))
        config = cls(
            serial=serial,
            components=components,
            poll_rate_ms=payload.get("poll_rate_ms", 1000),
            show_signal_readouts=payload.get("show_signal_readouts", False),
        )
        config.validate()
        return config

    def save(self, path: Path) -> None:
        self.validate()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_suffix(path.suffix + ".tmp")
        temp_path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        os.replace(temp_path, path)
