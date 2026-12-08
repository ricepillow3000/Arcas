# CI only: what a person does with a downloaded Arcas.exe, as new-user and tester both run it. Explorer opens it, as a
# double-click does: Start-Process launches with Windows' "no UI" flag, so the warning for a file from the internet
# can't show and Windows reports "canceled by the user" (the first try of this test)
# Usage (PowerShell): double-click.ps1 <path of Arcas.exe> <proof folder for clicks.log and screenshots>
param([string]$exe, [string]$proof)
$hand = Start-Process powershell -PassThru -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
  "$PSScriptRoot\click-like-a-user.ps1", $proof, '8'
$log = "$proof\clicks.log"   # (Select-String on a file not there yet stops the step, whatever -ErrorAction says)
for ($i = 0; $i -lt 120 -and -not ((Test-Path $log) -and (Select-String -Quiet 'ready' $log)); $i++) { Start-Sleep -Milliseconds 500 }
$t = [Diagnostics.Stopwatch]::StartNew()
Start-Process explorer.exe -ArgumentList "`"$exe`""
$p = $null   # the first Arcas.exe from Downloads (one-file apps start a second copy of themselves)
$tries = 1   # Windows' SmartScreen app sometimes never opens on a fresh runner (2026-10-15: 3 of ~10 runs), so
while (-not $p -and $t.Elapsed.TotalSeconds -lt 300) {   # nothing starts and nothing asks: a person double-clicks again
  Start-Sleep -Milliseconds 500
  $p = Get-Process Arcas -ErrorAction SilentlyContinue | Where-Object Path -eq $exe | Sort-Object StartTime | Select-Object -First 1
  $asking = Get-Process CHXSmartScreen -ErrorAction SilentlyContinue | Where-Object MainWindowHandle -ne 0   # its box is up: the clicker answers it
  if (-not $p -and -not $asking -and $tries -lt 3 -and $t.Elapsed.TotalSeconds -gt 60 * $tries) {
    $tries++; "nothing on screen after $([int]$t.Elapsed.TotalSeconds) s - double-clicking again (try $tries)"
    Start-Process explorer.exe -ArgumentList "`"$exe`"" }
  # still nothing after 3 double-clicks: the runner's SmartScreen is broken (2026-10-15, main too), not our app.
  # Start the file itself - no shell, so no prompt - and say loudly that the warning path went untested
  if (-not $p -and -not $asking -and $tries -eq 3 -and $t.Elapsed.TotalSeconds -gt 180) {
    $tries++; "::warning::Windows never showed its SmartScreen box after 3 double-clicks - started Arcas.exe directly. The install, pane and uninstall are still tested; the 'Run anyway' step is NOT, this run."
    $p = [Diagnostics.Process]::Start([Diagnostics.ProcessStartInfo]@{ FileName = $exe; UseShellExecute = $false }) } }
if ($p) { $null = $p.Handle; $done = $p.WaitForExit(300000) }   # (a handle taken while it runs keeps its exit code)
Start-Sleep 2; Stop-Process $hand -ErrorAction SilentlyContinue
Get-Content "$proof\clicks.log" -ErrorAction SilentlyContinue
if (-not $p) { throw "the double-clicked file never started (a Windows warning nobody answered? see the windows: lines above)" }
"install finished in {0:N0} s (from the double-click, warnings included), exit {1}" -f $t.Elapsed.TotalSeconds, $p.ExitCode
if (-not $done -or $p.ExitCode -ne 0) { Get-Content "$env:LOCALAPPDATA\AnomalyHunter\server.log" -ErrorAction SilentlyContinue; throw "install failed" }
