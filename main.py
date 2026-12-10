"""Inkwell pneumatic control dashboard."""

from __future__ import annotations

import asyncio
from collections import deque
import hmac
import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from nicegui import app, ui
from nicegui.elements.log import Log
from pymodbus.exceptions import ModbusIOException
from serial.tools import list_ports

from inkwell_dashboard.gcode import parse_gcode, parse_gcode_program
from inkwell_dashboard.data_logging import GCodeRunDataLogger
from inkwell_dashboard.hardware import ModbusController, TRACE_LEVEL
from inkwell_dashboard.models import (
    DashboardConfig,
    PneumaticComponent,
    SerialSettings,
)

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
LOG_PATH = ROOT / "logs" / "inkwell.log"
DATA_LOG_PATH = ROOT / "logs" / "data.csv"
LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
log_formatter = logging.Formatter(LOG_FORMAT)
root_logger = logging.getLogger()
root_logger.setLevel(TRACE_LEVEL)
logging.getLogger("pymodbus.logging").setLevel(logging.CRITICAL)
if not any(
    isinstance(handler, logging.StreamHandler)
    and not isinstance(handler, logging.FileHandler)
    for handler in root_logger.handlers
):
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(log_formatter)
    root_logger.addHandler(console_handler)
file_handler = next(
    (
        handler
        for handler in root_logger.handlers
        if isinstance(handler, RotatingFileHandler)
        and Path(handler.baseFilename) == LOG_PATH
    ),
    None,
)
if file_handler is None:
    file_handler = RotatingFileHandler(
        LOG_PATH,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    root_logger.addHandler(file_handler)
file_handler.setLevel(logging.INFO)
file_handler.setFormatter(log_formatter)

logger = logging.getLogger(__name__)


class NiceGuiLogHandler(logging.Handler):
    def __init__(self, log_element: Log) -> None:
        super().__init__(level=TRACE_LEVEL)
        self.log_element = log_element
        self.view_level = logging.INFO
        self.records: deque[logging.LogRecord] = deque(maxlen=200)
        self.paused = False
        self.setFormatter(
            logging.Formatter(
                "%(asctime)s,%(msecs)03d [%(levelname)s] %(name)s: %(message)s",
                "%H:%M:%S",
            )
        )

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)
        if not self.paused and record.levelno >= self.view_level:
            self._push(record)

    def set_view_level(self, level: int) -> None:
        self.view_level = level
        self._render_records()

    def clear_display(self) -> None:
        self.records.clear()
        self.log_element.clear()

    def set_paused(self, paused: bool) -> None:
        was_paused = self.paused
        self.paused = paused
        if was_paused and not paused:
            self._render_records()

    def _render_records(self) -> None:
        self.log_element.clear()
        for record in self.records:
            if record.levelno >= self.view_level:
                self._push(record)

    def _push(self, record: logging.LogRecord) -> None:
        if record.levelno >= logging.ERROR:
            color = "text-red-400"
        elif record.levelno >= logging.WARNING:
            color = "text-amber-700"
        else:
            color = "text-blue-800"
        self.log_element.push(self.format(record), classes=color)


LOG_LEVELS = {
    "TRACE": TRACE_LEVEL,
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}

config = DashboardConfig.load(CONFIG_PATH)
hardware = ModbusController()
values: dict[str, float] = {}
data_unavailable_reason = (
    "Not connected. Connect to a serial device to view pressure readings."
)
setpoint = next(
    (
        component.minimum
        for component in config.components
        if component.name == "Extrusion Pressure Setpoint"
        and component.role == "Command"
        and component.value_type == "analog"
    ),
    next(
        component.minimum
        for component in config.components
        if component.role == "Command" and component.value_type == "analog"
    ),
)
last_command = "Ready"
emergency_stopped = False
output_states: dict[str, bool] = {}
active_data_logger: GCodeRunDataLogger | None = None
data_capture_error: str | None = None
gcode_program_running = False
poll_interval_changed = asyncio.Event()


def setpoint_component() -> PneumaticComponent:
    component = next(
        (
            item
            for item in config.components
            if item.name == "Extrusion Pressure Setpoint"
            and item.role == "Command"
            and item.value_type == "analog"
        ),
        next(
            (
                item
                for item in config.components
                if item.role == "Command" and item.value_type == "analog"
            ),
            None,
        ),
    )
    if component is None:
        raise ValueError("Configure an Extrusion Pressure Setpoint command component.")
    return component


def pressure_measurement_components(
) -> tuple[PneumaticComponent | None, PneumaticComponent | None]:
    measurements = [
        item for item in config.components if item.role == "Measurement"
    ]
    system_component = next(
        (item for item in measurements if item.name == "Extrusion Pressure"),
        measurements[0] if measurements else None,
    )
    tool_component = next(
        (item for item in measurements if item.name == "Tool Pressure"),
        measurements[1] if len(measurements) > 1 else None,
    )
    return system_component, tool_component


async def apply_gcode(line: str, *, log_pressure_command: bool = True) -> str:
    global setpoint, last_command, emergency_stopped
    command = parse_gcode(line)
    if command.action == "estop":
        emergency_stopped = True
        setpoint = 0
        try:
            await hardware.emergency_stop(setpoint_component())
        except Exception:
            last_command = "M112 — stop latched; failed to command zero pressure"
            logger.exception("Emergency stop could not command zero pressure")
            raise
        record_data_sample()
        last_command = "M112 — software emergency stop latched; pressure setpoint commanded to 0"
        return _log_gcode_result(last_command, logging.WARNING, line.strip())
    if command.action == "reset_estop":
        await hardware.clear_emergency_stop()
        emergency_stopped = False
        last_command = "M999 — software emergency stop cleared"
        return _log_gcode_result(last_command, command=line.strip())
    if command.action == "dwell":
        assert command.duration_ms is not None
        await asyncio.sleep(command.duration_ms / 1000)
        last_command = f"Paused for {command.duration_ms:g} ms"
        return _log_gcode_result(last_command, command=line.strip())
    if emergency_stopped:
        raise RuntimeError("Software emergency stop is active; clear it with M999.")
    if command.action == "set_output":
        assert command.pin is not None
        assert command.output_value is not None
        component_name = (
            "Vacuum Select"
            if command.pin == "vacuum_select"
            else f"Tool Select T{command.pin[1]}"
        )
        component = next(
            (item for item in config.components if item.name == component_name),
            None,
        )
        if (
            component is None
            or component.role != "Command"
            or component.value_type != "on/off"
            or component.device_id != 2
        ):
            raise ValueError(f"{command.pin} is not configured as a device-2 on/off command.")
        await hardware.write_output_state(component, command.output_value)
        output_states[component.name] = command.output_value
        record_data_sample()
        value_text = "on" if command.output_value else "off"
        last_command = f"SET_PIN PIN={command.pin} VALUE={value_text}"
        return _log_gcode_result(
            last_command, command=line.strip()
        )

    component = setpoint_component()
    assert command.pressure is not None
    await hardware.write_command(component, command.pressure)
    setpoint = command.pressure
    record_data_sample()
    last_command = f"SET_PIN PIN=ink_pressure VALUE={setpoint:g}"
    message = f"{last_command} — set pressure to {setpoint:g} {component.units}"
    if log_pressure_command:
        _log_gcode_result(message, command=line.strip())
    return message


def _log_gcode_result(
    message: str, level: int = logging.INFO, command: str | None = None
) -> str:
    if command is not None:
        logger.log(level, "G-code command: %s", command)
    else:
        logger.log(level, "G-code result: %s", message)
    return message


def record_data_sample() -> None:
    global active_data_logger, data_capture_error
    capture = active_data_logger
    if capture is None:
        return
    try:
        system_component, tool_component = pressure_measurement_components()
        capture.write_sample(
            elapsed_ms=capture.elapsed_ms(),
            pressure_setpoint=setpoint,
            system_pressure=(
                values.get(system_component.name)
                if system_component is not None
                else None
            ),
            tool_pressure=(
                values.get(tool_component.name)
                if tool_component is not None
                else None
            ),
            vacuum_select=output_states.get("Vacuum Select"),
            t0_select=output_states.get("Tool Select T0"),
        )
    except Exception as error:
        data_capture_error = f"CSV data logging stopped: {error}"
        active_data_logger = None
        poll_interval_changed.set()
        logger.exception("Could not write G-code telemetry to %s", DATA_LOG_PATH)
        try:
            capture.close()
        except OSError:
            logger.exception("Could not close G-code telemetry file")


async def polling_loop() -> None:
    global values, data_unavailable_reason
    loop = asyncio.get_running_loop()
    last_poll_error: str | None = None
    while True:
        poll_started = loop.time()
        poll_completed = False
        if not hardware.connected:
            values = {}
            hardware.signal_values.clear()
            hardware.status = "Not connected"
            data_unavailable_reason = (
                "Not connected. Connect to a serial device to view pressure readings."
            )
            last_poll_error = None
        else:
            try:
                values = await hardware.read_measurements(config.components)
                poll_completed = True
                data_unavailable_reason = ""
                if last_poll_error is not None:
                    logger.info("Modbus polling recovered")
                    last_poll_error = None
            except (ConnectionError, OSError, ModbusIOException) as error:
                poll_completed = True
                values = {}
                hardware.signal_values.clear()
                data_unavailable_reason = f"Pressure read failed: {error}"
                hardware.status = f"Polling error: {error}"
                error_message = str(error)
                if error_message != last_poll_error:
                    logger.warning("Modbus polling failed: %s", error)
                    last_poll_error = error_message
            except Exception as error:
                poll_completed = True
                values = {}
                hardware.signal_values.clear()
                data_unavailable_reason = f"Pressure read failed: {error}"
                hardware.status = f"Polling error: {error}"
                logger.exception("Unexpected Modbus polling failure")
                last_poll_error = str(error)
        capture = active_data_logger
        if poll_completed and capture is not None:
            record_data_sample()

        poll_interval_changed.clear()
        interval_ms = (
            active_data_logger.sample_interval_ms
            if active_data_logger is not None
            else config.poll_rate_ms
        )
        remaining = interval_ms / 1000 - (loop.time() - poll_started)
        if remaining > 0:
            try:
                await asyncio.wait_for(
                    poll_interval_changed.wait(), timeout=remaining
                )
            except asyncio.TimeoutError:
                pass
            else:
                poll_interval_changed.clear()
        else:
            poll_interval_changed.clear()


@app.on_startup
async def start_services() -> None:
    asyncio.create_task(polling_loop())


@app.on_shutdown
async def stop_services() -> None:
    global active_data_logger
    capture = active_data_logger
    active_data_logger = None
    poll_interval_changed.set()
    if capture is not None:
        try:
            capture.close()
        except OSError:
            logger.exception("Could not close G-code telemetry file")
    await hardware.close()


async def websocket_control(websocket: WebSocket) -> None:
    expected_token = os.getenv("INKWELL_CONTROL_TOKEN", "")
    if not expected_token:
        await websocket.close(code=1008, reason="Remote control token is missing or invalid")
        return
    await websocket.accept()
    try:
        try:
            authentication: dict[str, Any] = await asyncio.wait_for(
                websocket.receive_json(), timeout=10
            )
        except (asyncio.TimeoutError, ValueError):
            await websocket.close(code=1008, reason="Authentication required")
            return
        if not isinstance(authentication, dict):
            await websocket.close(code=1008, reason="Authentication required")
            return
        supplied_token = authentication.get("token", "")
        if (
            authentication.get("type") != "auth"
            or not isinstance(supplied_token, str)
            or not hmac.compare_digest(supplied_token, expected_token)
        ):
            await websocket.close(code=1008, reason="Remote control token is invalid")
            return
        await websocket.send_json({"ok": True, "message": "Authenticated"})
        while True:
            message: dict[str, Any] = await websocket.receive_json()
            if message.get("type") != "gcode" or not isinstance(message.get("line"), str):
                await websocket.send_json({"ok": False, "error": "Expected {type: 'gcode', line: string}."})
                continue
            try:
                result = await apply_gcode(message["line"])
                await websocket.send_json({"ok": True, "message": result})
            except (ValueError, RuntimeError, IOError) as error:
                await websocket.send_json({"ok": False, "error": str(error)})
    except WebSocketDisconnect:
        logger.info("Remote control client disconnected")


app.add_api_websocket_route("/ws/control", websocket_control)


def gauge_options(title: str, minimum: float, maximum: float) -> dict[str, Any]:
    return {
        "series": [
            {
                "type": "gauge",
                "min": minimum,
                "max": maximum,
                "splitNumber": 10,
                "axisTick": {"splitNumber": 1},
                "progress": {"show": True},
                "axisLine": {"lineStyle": {"width": 12}},
                "detail": {"formatter": "psi", "valueAnimation": False},
                "title": {"show": True, "offsetCenter": [0, "90%"]},
                "data": [],
            }
        ]
    }


@ui.page("/")
def dashboard() -> None:
    async def send_component_command(
        component: PneumaticComponent, value: float | None
    ) -> None:
        if value is None:
            ui.notify("Enter a value for this component.", type="negative")
            return
        if emergency_stopped:
            ui.notify(
                "Software emergency stop is active; clear it with M999.",
                type="negative",
            )
            return
        try:
            await hardware.write_command(component, value)
            if component.name in ("Vacuum Select", "Tool Select T0"):
                output_states[component.name] = bool(value)
            record_data_sample()
            logger.info("Component command sent: %s=%g", component.name, value)
            ui.notify(f"{component.name} command sent.", type="positive")
        except Exception as error:
            logger.exception("Could not send command for %s", component.name)
            ui.notify(str(error), type="negative")

    with ui.header().classes("items-center justify-between bg-slate-900 text-white"):
        with ui.row().classes("items-center gap-2"):
            navigation_button = ui.button(
                icon="menu",
                on_click=lambda: navigation_drawer.toggle(),
            ).props("flat round").tooltip("Toggle navigation")
            ui.label("INKWELL  /  CONTROL").classes(
                "text-lg font-bold tracking-wide"
            )
        stop_button = ui.button(
            "E-STOP", icon="warning", color="red", on_click=lambda: toggle_estop()
        ).props("unelevated")

    with ui.left_drawer(value=True, bordered=True).classes(
        "bg-white"
    ) as navigation_drawer:
        with ui.tabs().props("vertical").classes("w-64") as tabs:
            dashboard_tab = ui.tab("dashboard", label="Control", icon="speed")
            log_tab = ui.tab("log", label="Log", icon="receipt_long")
            serial_tab = ui.tab("serial", label="Modbus / Serial", icon="settings")
            component_tab = ui.tab("components", label="Pneumatics Setup", icon="tune")

    with ui.row().classes("w-full items-start"):
        with ui.tab_panels(tabs, value=dashboard_tab).classes("w-full"):
            with ui.tab_panel(dashboard_tab):
                with ui.row().classes("w-full justify-around items-center"):
                    with ui.column().classes("items-center gap-0"):
                        system_gauge = ui.echart(
                            gauge_options("psi", 0, 100)
                        ).classes("w-80 h-72")
                        system_readout = ui.label().classes("text-2xl -mt-2")
                        system_readout.set_visibility(False)
                    with ui.column().classes("items-center gap-0"):
                        tool_gauge = ui.echart(
                            gauge_options("psi", 0, 100)
                        ).classes("w-80 h-72")
                        tool_readout = ui.label().classes("text-2xl -mt-2")
                        tool_readout.set_visibility(False)
                with ui.tabs().classes("w-full") as command_tabs:
                    pressure_tab = ui.tab("System Control", icon="tune")
                    gcode_tab = ui.tab("G-code", icon="code")
                with ui.tab_panels(command_tabs, value=pressure_tab).classes("w-full"):
                    with ui.tab_panel(pressure_tab):
                        with ui.row().classes("items-center"):
                            ui.label("Set System Pressure").classes("text-xl")
                            ui.label("[psi]").classes("text-xl")
                            pressure_value = ui.number(
                                value=setpoint,
                                min=setpoint_component().minimum,
                                max=setpoint_component().maximum,
                                step=1.0,
                            ).classes("text-xl")
                            ui.button(
                                "Apply",
                                icon="send",
                                on_click=lambda: submit_pressure(pressure_value.value),
                            )

                        @ui.refreshable
                        def render_command_controls() -> None:
                            pressure_component = setpoint_component()
                            other_commands = [
                                component
                                for component in config.components
                                if component.role == "Command"
                                and component is not pressure_component
                            ]
                            if not other_commands:
                                #ui.label("Add command components in Pneumatics Setup.")
                                pass
                            for component in other_commands:
                                with ui.row().classes("items-center"):
                                    ui.label(component.name).classes("text-xl")
                                    if component.value_type == "on/off":
                                        ui.switch(
                                            value=False,
                                            on_change=lambda event, item=component: send_component_command(
                                                item, float(event.value)
                                            ),
                                        )
                                    else:
                                        ui.label(("[", component.units, "]") or "").classes("text-xl")
                                        value_input = ui.number(
                                            value=component.minimum,
                                            min=component.minimum,
                                            max=component.maximum,
                                        ).classes("text-xl")
                                        ui.button(
                                            "Apply",
                                            icon="send",
                                            on_click=lambda item=component, control=value_input: send_component_command(
                                                item, float(control.value)
                                            ),
                                        )
                        render_command_controls()
                        ui.separator()
                        pressure_feedback = ui.label().classes("text-sm")
                                                
                    with ui.tab_panel(gcode_tab):
                        gcode_sample_interval = ui.select(
                            [50, 100, 200],
                            value=100,
                            label="G-code polling interval (ms)",
                        ).classes("w-64")
                        gcode_input = ui.textarea(
                            "G-code",
                            placeholder=(
                                "SET_PIN PIN=ink_pressure VALUE=12.5\n"
                                "SET_PIN PIN=vacuum_select VALUE=on\n"
                                "SET_PIN PIN=t0_select VALUE=off\nM112"
                            ),
                        ).props("rows=10").classes("w-full")
                        ui.button(
                            "Run commands",
                            icon="play_arrow",
                            on_click=lambda: submit_gcode(
                                gcode_input.value, gcode_sample_interval.value
                            ),
                        )
                        command_feedback = ui.label(last_command).classes(
                            "text-sm whitespace-pre-line"
                        )

            with ui.tab_panel(log_tab):
                ui.label("Application log").classes("text-xl font-bold")
                with ui.row().classes("items-center"):
                    log_level_select = ui.select(
                        list(LOG_LEVELS),
                        value="INFO",
                        label="Show this level and above",
                    )
                log_view = ui.log(max_lines=200).classes(
                    "w-full h-96 bg-white font-mono text-sm p-3 rounded border"
                )
                log_handler = NiceGuiLogHandler(log_view)
                root_logger.addHandler(log_handler)

                async def scroll_log_to_latest() -> None:
                    await ui.run_javascript(
                        f"""
                        const log = getElement({log_view.id});
                        if (log?.$refs?.qRef) {{
                            const scrollArea = log.$refs.qRef;
                            scrollArea.setScrollPosition(
                                'vertical',
                                scrollArea.getScrollTarget().scrollHeight
                            );
                        }}
                        """
                    )

                async def toggle_log_pause() -> None:
                    paused = not log_handler.paused
                    log_handler.set_paused(paused)
                    log_pause_button.set_text(
                        "Resume live" if paused else "Pause live"
                    )
                    if not paused:
                        await scroll_log_to_latest()

                with ui.row().classes("items-center"):
                    ui.button(
                        "Clear display",
                        icon="delete_sweep",
                        on_click=log_handler.clear_display,
                    )
                    log_pause_button = ui.button(
                        "Pause live",
                        icon="pause",
                        on_click=toggle_log_pause,
                    )
                    ui.button(
                        "Scroll to latest",
                        icon="vertical_align_bottom",
                        on_click=scroll_log_to_latest,
                    )

                def update_log_level(event: Any) -> None:
                    level = LOG_LEVELS[event.value]
                    file_handler.setLevel(level)
                    log_handler.set_view_level(level)

                log_level_select.on_value_change(update_log_level)
                ui.context.client.on_disconnect(
                    lambda: root_logger.removeHandler(log_handler)
                )

            with ui.tab_panel(serial_tab):
                ui.label("Serial connection").classes("text-xl font-bold")
                detected_ports = [port.device for port in list_ports.comports()]
                port_options = sorted(set(detected_ports + ([config.serial.port] if config.serial.port else [])))
                port_select = ui.select(
                    port_options,
                    value=config.serial.port or None,
                    label="Serial port",
                    with_input=True,
                ).classes("w-80")
                with ui.row():
                    baud_input = ui.select(
                        [9600, 19200, 38400, 57600, 115200, 128000, 256000],
                        value=config.serial.baudrate,
                        label="Baud rate",
                    )
                    bits_select = ui.select(
                        [5, 6, 7, 8], value=config.serial.bytesize, label="Data bits"
                    )
                    parity_select = ui.select(
                        ["N", "E", "O"], value=config.serial.parity, label="Parity"
                    )
                    stop_select = ui.select(
                        [1, 1.5, 2], value=config.serial.stopbits, label="Stop bits"
                    )
                    timeout_input = ui.number(
                        "Timeout (s)", value=config.serial.timeout, min=0.1, step=0.1
                    )
                with ui.row().classes("items-center"):
                    poll_rate_input = ui.number(
                        "Poll rate (ms)",
                        value=config.poll_rate_ms,
                        min=100,
                        step=100,
                    )
                    signal_readouts_toggle = ui.switch(
                        "Enable signal readouts", value=config.show_signal_readouts
                    ).bind_value(config, "show_signal_readouts")
                    ui.button(
                        "Save settings",
                        icon="save",
                        on_click=lambda: save_modbus_preferences(),
                    )
                ui.label(
                    "Select a serial port and press Connect to begin hardware I/O. "
                    "Verify all register mappings before sending commands."
                ).classes("text-amber-800")
                serial_feedback = ui.label(hardware.status)
                ui.button(
                    "Connect",
                    icon="link",
                    on_click=lambda: connect_serial(),
                )

            with ui.tab_panel(component_tab):
                ui.label("Pneumatic components").classes("text-xl font-bold")
                ui.label("Measurement inputs and command outputs are configured independently.")

                @ui.refreshable
                def render_components() -> None:
                    for component in config.components:
                        with ui.expansion(component.name, icon="settings").classes("w-full"):
                            if component.allow_delete:
                                with ui.row().classes("w-full justify-end"):
                                    with ui.dialog() as delete_dialog, ui.card():
                                        ui.label("Delete this component?")
                                        ui.label(
                                            "This removes it from the current configuration. "
                                            "Save components to persist the change."
                                        )
                                        with ui.row().classes("justify-end"):
                                            ui.button(
                                                "Cancel",
                                                on_click=delete_dialog.close,
                                            )
                                            ui.button(
                                                "Delete",
                                                color="negative",
                                                icon="delete",
                                                on_click=lambda item=component, dialog=delete_dialog: delete_component(
                                                    item, dialog
                                                ),
                                            )
                                    ui.button(
                                        "Delete component",
                                        icon="delete",
                                        color="negative",
                                        on_click=delete_dialog.open,
                                    )
                            with ui.grid(columns=3).classes("w-full"):
                                ui.input("Name").bind_value(component, "name")
                                ui.input("Model").bind_value(component, "model")
                                ui.select(
                                    ["Command", "Measurement"], label="Role"
                                ).bind_value(component, "role")
                                ui.select(["analog", "on/off"], label="Value type").bind_value(
                                    component, "value_type"
                                )
                                ui.number("Value minimum").bind_value(component, "minimum")
                                ui.number("Value maximum").bind_value(component, "maximum")
                                ui.input("Units").bind_value(component, "units")
                                ui.number("Signal minimum").bind_value(component, "signal_min")
                                ui.number("Signal maximum").bind_value(component, "signal_max")
                                ui.input("Signal units").bind_value(
                                    component, "signal_units"
                                )
                                ui.number("Modbus device ID", min=1, max=247).bind_value(
                                    component, "device_id"
                                )
                                ui.input("Device pin").bind_value(component, "pin")
                                ui.number("Device register", min=0, max=65535).bind_value(
                                    component, "register"
                                )
                                ui.number("Scale", min=0.000001, step=0.001).bind_value(
                                    component, "scale"
                                )
                render_components()
                component_feedback = ui.label()
                with ui.row():
                    ui.button("Add component", icon="add", on_click=lambda: add_component())
                    ui.button(
                        "Save components",
                        icon="save",
                        on_click=lambda: save_components(),
                    )

    with ui.footer().classes("items-center bg-gray-100"):
        status_label = ui.label(hardware.status).classes("text-sm text-slate-600")

    async def toggle_estop() -> None:
        try:
            await apply_gcode("M999" if emergency_stopped else "M112")
        except (ValueError, RuntimeError, IOError) as error:
            ui.notify(str(error), type="negative")
        pressure_value.set_value(setpoint)
        #pressure_command.set_text(f"Command display: {last_command}")
        command_feedback.set_text(last_command)
        stop_button.set_text("E-STOP ACTIVE" if emergency_stopped else "E-STOP")
        stop_button.props("color=grey" if emergency_stopped else "color=red")
        command_feedback.set_text(last_command)

    async def submit_pressure(value: float | None) -> None:
        if value is None:
            return
        try:
            pressure = float(value)
            message = await apply_gcode(
                f"SET_PIN PIN=ink_pressure VALUE={pressure:g}",
                log_pressure_command=False,
            )
            logger.info(
                "Component command sent: System Pressure=%g%s",
                pressure,
                setpoint_component().units,
            )
            pressure_value.set_value(setpoint)
            pressure_feedback.set_text(message)
            command_feedback.set_text(last_command)
        except (ValueError, RuntimeError, IOError) as error:
            pressure_feedback.set_text(str(error))
            ui.notify(str(error), type="negative")

    async def submit_gcode(
        program: str | None, sample_interval_ms: int | None
    ) -> None:
        global active_data_logger, data_capture_error, gcode_program_running
        try:
            commands = parse_gcode_program(program or "")
        except (ValueError, RuntimeError, IOError) as error:
            command_feedback.set_text(str(error))
            ui.notify(str(error), type="negative")
            return

        if sample_interval_ms not in (50, 100, 200):
            message = "Select a G-code data sample interval of 50, 100, or 200 ms."
            command_feedback.set_text(message)
            ui.notify(message, type="negative")
            return
        if gcode_program_running:
            ui.notify("A G-code program is already running.", type="negative")
            return
        try:
            capture = GCodeRunDataLogger(DATA_LOG_PATH, sample_interval_ms)
        except OSError as error:
            logger.exception("Could not start G-code telemetry file %s", DATA_LOG_PATH)
            ui.notify(f"Could not start G-code data logging: {error}", type="negative")
            return

        gcode_program_running = True
        active_data_logger = capture
        data_capture_error = None
        poll_interval_changed.set()
        results = []
        try:
            for line_number, line, _ in commands:
                try:
                    message = await apply_gcode(line)
                except (ValueError, RuntimeError, IOError) as error:
                    results.append(f"Line {line_number} failed: {error}")
                    command_feedback.set_text("\n".join(results))
                    ui.notify(str(error), type="negative")
                    return

                results.append(f"Line {line_number}: {message}")
                command_feedback.set_text("\n".join(results))
                pressure_value.set_value(setpoint)
                stop_button.set_text("E-STOP ACTIVE" if emergency_stopped else "E-STOP")
                stop_button.props("color=grey" if emergency_stopped else "color=red")
            command_feedback.set_text("\n".join(results))
        finally:
            if active_data_logger is capture:
                active_data_logger = None
            gcode_program_running = False
            poll_interval_changed.set()
            try:
                capture.close()
            except OSError as error:
                data_capture_error = f"Could not close G-code data log: {error}"
                logger.exception("Could not close G-code telemetry file")
            if data_capture_error is not None:
                ui.notify(data_capture_error, type="negative")

    async def connect_serial() -> None:
        global values, data_unavailable_reason
        new_settings = SerialSettings(
            port=port_select.value or "",
            baudrate=int(baud_input.value),
            bytesize=int(bits_select.value),
            parity=parity_select.value,
            stopbits=float(stop_select.value),
            timeout=float(timeout_input.value),
        )
        try:
            new_settings.validate()
            if not new_settings.port.strip():
                raise ValueError("Select a serial port before connecting.")
            config.serial = new_settings
            apply_modbus_preferences()
            values = {}
            data_unavailable_reason = "Waiting for pressure readings."
            await hardware.connect(new_settings)
            if emergency_stopped:
                await hardware.emergency_stop(setpoint_component())
            serial_feedback.set_text(hardware.status)
            status_label.set_text(hardware.status)
            ui.notify(hardware.status, type="positive")
        except Exception as error:
            logger.exception("Could not apply serial settings")
            data_unavailable_reason = f"Could not connect: {error}"
            serial_feedback.set_text(f"Connection error: {error}")
            status_label.set_text(f"Connection error: {error}")
            ui.notify(str(error), type="negative")

    def apply_modbus_preferences() -> None:
        poll_rate = poll_rate_input.value
        if poll_rate is None or not float(poll_rate).is_integer():
            raise ValueError("Poll rate must be a whole number of milliseconds.")
        config.poll_rate_ms = int(poll_rate)
        config.show_signal_readouts = signal_readouts_toggle.value
        config.save(CONFIG_PATH)

    def save_modbus_preferences() -> None:
        try:
            apply_modbus_preferences()
            ui.notify("Modbus settings saved.", type="positive")
        except (TypeError, ValueError, OSError) as error:
            logger.exception("Could not save Modbus settings")
            ui.notify(str(error), type="negative")

    def add_component() -> None:
        config.components.append(
            PneumaticComponent(
                name=f"New Component {len(config.components) + 1}",
                model="",
                role="Command",
                value_type="on/off",
                minimum=0,
                maximum=1,
                units="",
                signal_min=0,
                signal_max=1,
                signal_units="",
                device_id=1,
                pin="",
                register=0,
                scale=1,
            )
        )
        render_components.refresh()

    def delete_component(component: PneumaticComponent, dialog) -> None:
        if not component.allow_delete:
            dialog.close()
            ui.notify(
                "Deleting this component is disabled in configuration.",
                type="negative",
            )
            return

        remaining_commands = [
            item
            for item in config.components
            if item is not component
            and item.role == "Command"
            and item.value_type == "analog"
        ]
        if not remaining_commands:
            dialog.close()
            ui.notify(
                "At least one analog command component must remain.",
                type="negative",
            )
            return

        dialog.close()
        config.components[:] = [
            item for item in config.components if item is not component
        ]
        values.pop(component.name, None)
        hardware.signal_values.pop(component.name, None)
        render_components.refresh()
        render_command_controls.refresh()
        component_feedback.set_text(
            "Component removed. Save components to persist the change."
        )

    def save_components() -> None:
        try:
            for component in config.components:
                component.device_id = int(component.device_id)
                component.register = int(component.register)
            config.validate()
            config.save(CONFIG_PATH)
            render_command_controls.refresh()
            component_feedback.set_text("Component settings saved.")
            ui.notify("Component settings saved.", type="positive")
        except (ValueError, OSError) as error:
            component_feedback.set_text(f"Could not save: {error}")
            ui.notify(str(error), type="negative")

    def refresh_dashboard() -> None:
        nonlocal data_unavailable_notified
        system_component, tool_component = pressure_measurement_components()
        system = values.get(system_component.name) if system_component else None
        tool = values.get(tool_component.name) if tool_component else None
        system_signal = (
            hardware.signal_values.get(system_component.name)
            if system_component
            else None
        )
        tool_signal = (
            hardware.signal_values.get(tool_component.name) if tool_component else None
        )
        system_gauge.options["series"][0]["data"] = (
            [{"value": round(system, 1), "name": "System Pressure"}]
            if system is not None
            else []
        )
        tool_gauge.options["series"][0]["data"] = (
            [{"value": round(tool, 1), "name": "Tool Pressure"}]
            if tool is not None
            else []
        )
        system_gauge.update()
        tool_gauge.update()
        if system is not None and system_component is not None:
            readout = f"{system:.1f} {system_component.units}"
            if config.show_signal_readouts and system_signal is not None:
                signal_units = (
                    f" {system_component.signal_units}"
                    if system_component.signal_units
                    else ""
                )
                readout += f" ({system_signal:.3f}{signal_units})"
            system_readout.set_text(readout)
        system_readout.set_visibility(system is not None)
        if tool is not None and tool_component is not None:
            readout = f"{tool:.1f} {tool_component.units}"
            if config.show_signal_readouts and tool_signal is not None:
                signal_units = (
                    f" {tool_component.signal_units}" if tool_component.signal_units else ""
                )
                readout += f" ({tool_signal:.3f}{signal_units})"
            tool_readout.set_text(readout)
        tool_readout.set_visibility(tool is not None)
        data_available = system is not None and tool is not None
        if not data_available and not data_unavailable_notified:
            ui.notify(data_unavailable_reason or "Pressure data unavailable.", type="warning")
            data_unavailable_notified = True
        elif data_available:
            data_unavailable_notified = False
        status_label.set_text(hardware.status)
        #pressure_command.set_text(f"Command display: {last_command}")
        stop_button.set_text("E-STOP ACTIVE" if emergency_stopped else "E-STOP")
        stop_button.props("color=grey" if emergency_stopped else "color=red")

    data_unavailable_notified = False
    ui.timer(1, refresh_dashboard)


if __name__ in {"__main__", "__mp_main__"}:
    ui.run(
        title="Inkwell Control Dashboard",
        host=os.getenv("INKWELL_HOST", "127.0.0.1"),
        port=int(os.getenv("INKWELL_PORT", "8080")),
        reload=False,
    )
