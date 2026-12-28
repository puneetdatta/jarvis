---
name: jarvis
description: Start the Jarvis voice assistant on this computer. Use when the user's message is just "Jarvis" / "jarvis" / "/jarvis", or they say "start Jarvis", "open Jarvis", "launch Jarvis", "Jarvis on". Not for questions about building or changing Jarvis.
---

# Start Jarvis

Run this one command (PowerShell), nothing else first. Change the path to where your Jarvis folder is:

```powershell
& "C:\path\to\Jarvis\start_jarvis.ps1"
```

It starts Jarvis only if it is not already running (Jarvis also refuses a second copy itself) and waits up to 60 s for it to report ready.

Then reply in one or two lines with what the script printed, e.g. "Jarvis is up. Press Ctrl+Alt+J and talk." If it failed, show the last lines of `jarvis.log` in the Jarvis folder and say what went wrong.

To stop Jarvis: right-click its panel and choose Quit Jarvis.
