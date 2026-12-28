# Starts Jarvis if it isn't running and reports status. Used by the "jarvis" Claude skill.
$d = $PSScriptRoot
$listening = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 47321 -State Listen -ErrorAction SilentlyContinue
$bound = $null -ne (Get-NetTCPConnection -LocalPort 47321 -ErrorAction SilentlyContinue)
if ($listening -or $bound) { "Jarvis is already running (Ctrl+Alt+J)."; exit 0 }

$log = Join-Path $d "jarvis.log"
$before = if (Test-Path $log) { (Get-Item $log).Length } else { 0 }
Start-Process (Join-Path $d ".venv\Scripts\pythonw.exe") -ArgumentList "`"$(Join-Path $d 'jarvis.py')`"" -WorkingDirectory $d
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep 1
    if (Test-Path $log) {
        $fs = [IO.File]::Open($log, 'Open', 'Read', 'ReadWrite'); $fs.Seek($before, 'Begin') | Out-Null
        $new = (New-Object IO.StreamReader($fs)).ReadToEnd(); $fs.Close()
        if ($new -match "ready") { "Jarvis started and is ready (Ctrl+Alt+J)."; exit 0 }
        if ($new -match "failed|already running") { "Jarvis did not start: $new"; exit 1 }
    }
}
"Jarvis was launched but did not report ready within 60s - check $log"; exit 1
