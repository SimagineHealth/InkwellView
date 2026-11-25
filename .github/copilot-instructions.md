# Inkwell Control Dashboard

## Project purpose

Build a single-page NiceGUI dashboard for viewing and controlling a pneumatic
system. The application entry point is `main.py`; dependencies belong in
`requirements.txt`.

## Architecture and safety

- Keep hardware communication asynchronous and isolate it from UI rendering.
- Start disconnected with no simulated readings or outputs. Only open a serial
  connection after the user presses Connect; retain the last selected port and
  list all currently available ports in setup.
- Show `-` for unavailable pressure readings and notify the user when pressure
  data is unavailable; never substitute zero for missing data.
- Recreate/close the Modbus client when serial settings change.
- Surface serial and Modbus failures in the UI and logs; a polling failure must
  not terminate the polling loop. Log expected offline/communication polling
  failures without a traceback, and retain tracebacks for unexpected failures.
- Write application logs to the local, Git-ignored `logs/inkwell.log` file.
  The Log tab severity selector controls both displayed and file log levels;
  raw Modbus frames are logged at `TRACE`. Clearing or pausing the UI log
  display must not affect file logging.
- On emergency stop, latch output inhibition at the hardware-write boundary,
  issue the configured pressure setpoint command at zero, and block every other
  local or remote command output until explicitly reset with `M999` or the
  dashboard control. If the zero-pressure command fails, keep the stop latched
  and surface the failure. This is software-only, not a certified or
  hardware-enforced safety interlock.
- Keep user settings persistent in `config.json`, which is local and ignored by
  Git.

## Dashboard requirements

- Provide vertical tabs for Control, Log, Modbus/Serial Setup, and Pneumatics
  Setup.
- Keep an emergency-stop control in the header.
- Show system and tool pressure as analog gauges and numeric readouts.
- Provide an interactive pressure control; show a G-code command in the control
  display when it changes the setpoint.
- Support local G-code entry and remote control over WebSocket.
- Make serial port, baud rate, data bits, parity, stop bits, and timeout
  configurable. Discover ports and allow both Windows COM ports and POSIX
  device paths.
- Let users edit pneumatic component name, model, command/measurement role,
  on/off or analog value type, value range, units, signal range, Modbus device,
  pin, register, and scale.

## Default pneumatic components

| Name | Model | Role | Type | Value range | Units | Signal | Device | Pin | Register | Scale |
|---|---|---|---|---|---|---|---|---:|---:|---:|
| Extrusion Pressure | SMC ITV 1031-21 | Measurement | Analog | 0–70 | psi | 1–5 V | 01 | AI1+ | 0 | 0.001 |
| Extrusion Pressure Setpoint | SMC ITV 1031-21 | Command | Analog | 0–40 | psi | 0–5 V | 03 | AO1 | 0 | 0.001 |
| Tool Pressure | SMC ISE30A | Measurement | Analog | -14.5–145 | psi | 0.6–5 V | 01 | AO1 | 1 | 0.001 |

## Conventions

- Preserve the current module structure and use type annotations.
- Validate user-provided settings before saving or sending device commands.
- Add focused tests for parsing, persistence, and hardware-independent logic.
- Document any protocol assumptions and keep hardware-in-the-loop tests
  optional.
