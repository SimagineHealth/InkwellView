# Test websocket on Windows (Powershell)

## Start the app with a test token
Open a terminal to start the app.
```powershell
$env:INKWELL_CONTROL_TOKEN = "test-token"
.\.venv\Scripts\python.exe main.py
```
## Method 1 - With websocat
Install websocat as needed. 
Open a second terminal to run the websocket client.
```powershell
> .\websocat.exe ws://127.0.0.1:8080/ws/control 
{"type": "auth","token": "test-token"}
{"ok":true,"message":"Authenticated"}
{"type": "gcode", "line": "G4 P250"}
{"ok":true,"message":"Paused for 250 ms"}
```
(May need --linemode-strip-newlines for websocat on powershell)

## Method 2 — python script
Open a second terminal to run the websocket client
```powershell
$env:INKWELL_CONTROL_TOKEN = "test-token"
@'
import asyncio
import json
import os
from websockets import connect

async def main():
    async with connect("ws://127.0.0.1:8080/ws/control") as ws:
        await ws.send(json.dumps({
            "type": "auth",
            "token": os.environ["INKWELL_CONTROL_TOKEN"],
        }))
        print("Auth:", await ws.recv())

        await ws.send(json.dumps({"type": "gcode", "line": "G4 P250"}))
        print("G4:", await ws.recv())

asyncio.run(main())
'@ | .\.venv\Scripts\python.exe -
```

