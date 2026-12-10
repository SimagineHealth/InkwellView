# Inkwell Control Dashboard

NiceGUI dashboard for pneumatic pressure monitoring and control.
Requires Python 3.10 or newer.

## Quick start (Windows)

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python main.py
```

Open <http://127.0.0.1:8080>. The dashboard starts disconnected and displays
`-` for unavailable pressure readings. In **Modbus / Serial Setup**, the last
used port is preselected and available ports are listed. Press **Connect** to
open the serial connection; configuration is saved locally in `config.json`.
Each component's config-only `allow_delete` setting defaults to `true`; set it
to `false` in `config.json` to hide that component's delete control.
Application logs are written to `logs/inkwell.log`; use the **Log** tab to
view recent messages and select a minimum severity for both the view and file.
The log display can be cleared or paused independently of file logging.
**Resume live** displays buffered messages and follows new ones; **Scroll to
latest** returns the view to the newest messages. Raw Modbus frames are
recorded when the selected level is `TRACE`.

## G-code and remote control

The local G-code input and `/ws/control` WebSocket accept:

- `SET_PIN PIN=ink_pressure VALUE=<psi>` to set the configured pressure
  setpoint; for example, `SET_PIN PIN=ink_pressure VALUE=12.5`.
- `SET_PIN PIN=vacuum_select VALUE=on|off` to independently control the vacuum
  output.
- `SET_PIN PIN=t0_select VALUE=on|off` to independently control tool T0.
  `t1_select` through `t6_select` are also supported when the corresponding
  `Tool Select Tn` on/off component is configured on Modbus device 2. Each
  command writes only its specified output.
- `G4 P<milliseconds>` to pause execution for the specified non-negative
  duration. For example, `G4 P250` waits 250 ms before the next command; it
  does not change the pressure setpoint.
- `M112` to command zero pressure and latch the software emergency stop, blocking
  local and remote command outputs until reset.
- `M999` to clear the software stop.

G-code programs run commands in order and may contain up to twenty non-blank
commands. A `G4` dwell pauses that sequence; its `P` value is required and must
be a finite, non-negative number of milliseconds.
Running a program from the G-code tab appends pressure and selector samples to
`logs/data.csv`. Choose a temporary 50, 100, or 200 ms polling interval; each
row is recorded when a Modbus measurement poll completes. Each run starts with
an absolute local timestamp and column headers. Unavailable readings and
selector states not yet commanded are left blank.
Open [plot_last_gcode_run.ipynb](./plot_last_gcode_run.ipynb) in VS Code and
install notebook dependencies into the project environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-notebook.txt
```

In the notebook's kernel picker, select the project's `.venv` interpreter, then
run its code cell to plot pressure and output states from the latest run.

Set `INKWELL_CONTROL_TOKEN` to a strong secret to enable remote control. First
send `{"type":"auth","token":"<secret>"}`; after the successful auth response,
the WebSocket accepts G-code JSON such as
`{"type":"gcode","line":"SET_PIN PIN=ink_pressure VALUE=12.5"}` and responds
with a JSON status. For
network access, set `INKWELL_HOST` to the desired interface and protect the
dashboard with suitable network controls.
The emergency stop only inhibits commands issued through this application; it
is not a physical safety circuit. Use the machine's independent, hardware-rated
emergency stop.

## Modbus assumptions

Measurement components are read from input registers. The raw register value
is multiplied by the component scale to get a signal reading, then the
component's signal range is mapped linearly to its configured value range for
display. Analog commands map the configured value back to the signal range and
divide by scale before writing to holding registers; on/off commands are
written to coils. Component settings include signal units. The Modbus setup tab
lets users enable signal-value readouts and set the polling interval in
milliseconds.
Confirm these register tables and scaling conventions with the actual device
manuals before enabling hardware control.

Run the focused tests with `python -m unittest discover -s tests`.
