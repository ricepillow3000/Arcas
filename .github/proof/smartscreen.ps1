param([string]$Out)
Add-Type -AssemblyName System.Windows.Forms, System.Drawing, UIAutomationClient, UIAutomationTypes
Add-Type -TypeDefinition 'using System.Runtime.InteropServices; public static class Dpi { [DllImport("user32.dll")] public static extern bool SetProcessDPIAware(); }'
[void][Dpi]::SetProcessDPIAware()
New-Item -ItemType Directory -Force $Out | Out-Null
$ua = [System.Windows.Automation.AutomationElement]; $tree = [System.Windows.Automation.TreeScope]
$any = [System.Windows.Automation.Condition]::TrueCondition
function Shot($name, $r) {
  $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
  $full = New-Object System.Drawing.Bitmap $b.Width, $b.Height
  [System.Drawing.Graphics]::FromImage($full).CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
  if (-not $r) { $full.Save((Join-Path $Out "full-$name.png")) }
  if ($r) {
    $rect = New-Object System.Drawing.Rectangle ([int]$r.X), ([int]$r.Y), ([int]$r.Width), ([int]$r.Height)
    $full.Clone($rect, $full.PixelFormat).Save((Join-Path $Out "box-$name.png"))
  }
  $full.Dispose()
}
function Top($match) {
  foreach ($top in $ua::RootElement.FindAll($tree::Children, $any)) { if ($top.Current.Name -match $match) { return $top } }
  foreach ($p in Get-Process CHXSmartScreen -ErrorAction SilentlyContinue) { if ($match -eq 'SmartScreen' -and $p.MainWindowHandle -ne 0) { return $ua::FromHandle($p.MainWindowHandle) } }
}
function Words($el) {
  @($el.FindAll($tree::Descendants, $any) | ForEach-Object { "$($_.Current.ControlType.ProgrammaticName -replace '^ControlType\.', '')=$($_.Current.Name)" } | Where-Object { $_ -notmatch '=$' })
}
function Where-Is($el, $name) {
  $e = $el.FindFirst($tree::Descendants, (New-Object System.Windows.Automation.PropertyCondition($ua::NameProperty, $name)))
  if ($e) { $r = $e.Current.BoundingRectangle; $b = $el.Current.BoundingRectangle; "mark '$name': x=$([int]($r.X - $b.X)) y=$([int]($r.Y - $b.Y)) w=$([int]$r.Width) h=$([int]$r.Height) of box $([int]$b.Width)x$([int]$b.Height)" }
  return $e
}
function Press($e) { $pat = $null; if (-not $e.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pat)) { throw 'cannot press it' }; $pat.Invoke() }
$exe = "$env:USERPROFILE\Downloads\Arcas.exe"
"excel installed: $(Test-Path 'C:\Program Files\Microsoft Office')"
$t = [Diagnostics.Stopwatch]::StartNew(); $tries = 1; $seen = 0
Start-Process explorer.exe -ArgumentList "`"$exe`""
$box = $null
while (-not $box -and $t.Elapsed.TotalSeconds -lt 270) {
  Start-Sleep -Seconds 1
  $box = Top 'SmartScreen'
  if ($t.Elapsed.TotalSeconds -gt 15 * ($seen + 1)) { $seen++; "$([int]$t.Elapsed.TotalSeconds) s: windows = $((Get-Process | Where-Object MainWindowTitle | ForEach-Object { $_.MainWindowTitle }) -join ' | '); chx = $(@(Get-Process CHXSmartScreen -ErrorAction SilentlyContinue).Count)" }
  if (-not $box -and $tries -lt 3 -and $t.Elapsed.TotalSeconds -gt 60 * $tries) { $tries++; "no box after $([int]$t.Elapsed.TotalSeconds) s, double-clicking again"; Start-Process explorer.exe -ArgumentList "`"$exe`"" }
}
if (-not $box) { Shot 'nobox' $null; throw 'the Windows box never showed' }
Start-Sleep -Seconds 3
$r = $box.Current.BoundingRectangle
"before More info: $($r.X),$($r.Y) $($r.Width)x$($r.Height)"
Words $box
Shot '1-warning' $r
$more = Where-Is $box 'More info'; if (-not $more) { throw 'no More info to press' }
Press $more
Start-Sleep -Seconds 3
$box = Top 'SmartScreen'; $r = $box.Current.BoundingRectangle
"after More info: $($r.X),$($r.Y) $($r.Width)x$($r.Height)"
Words $box
Shot '2-runanyway' $r
$run = Where-Is $box 'Run anyway'; if (-not $run) { throw 'no Run anyway to press' }
Press $run
$cert = $null
for ($i = 0; $i -lt 90 -and -not $cert; $i++) { Start-Sleep -Seconds 1; $cert = Top '^Security Warning$' }
if ($cert) { Start-Sleep -Seconds 2; $r = $cert.Current.BoundingRectangle; "certificate box: $($r.X),$($r.Y) $($r.Width)x$($r.Height)"; Words $cert; [void](Where-Is $cert 'Yes'); Shot '3-certificate' $r } else { Shot 'nocert' $null }
Get-Process Arcas, certutil, CHXSmartScreen -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 2
Start-Process explorer.exe -ArgumentList "`"$env:USERPROFILE\Downloads`""
$fold = $null
for ($i = 0; $i -lt 60 -and -not $fold; $i++) {
  Start-Sleep -Seconds 1
  foreach ($top in $ua::RootElement.FindAll($tree::Children, $any)) { if ($top.Current.ClassName -eq 'CabinetWClass') { $fold = $top } }
}
if ($fold) { Start-Sleep -Seconds 3; $fr = $fold.Current.BoundingRectangle; "downloads folder: $($fr.X),$($fr.Y) $($fr.Width)x$($fr.Height)"; Words $fold; Shot '0-folder' $fr; Shot 'folder-full' $null }
