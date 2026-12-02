param([string]$Out)
Add-Type -AssemblyName System.Windows.Forms, System.Drawing, UIAutomationClient, UIAutomationTypes
Add-Type -TypeDefinition 'using System.Runtime.InteropServices; public static class Dpi { [DllImport("user32.dll")] public static extern bool SetProcessDPIAware(); }'
[void][Dpi]::SetProcessDPIAware()
New-Item -ItemType Directory -Force $Out | Out-Null
$ua = [System.Windows.Automation.AutomationElement]; $tree = [System.Windows.Automation.TreeScope]
function Shot($name, $r) {
  $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
  $full = New-Object System.Drawing.Bitmap $b.Width, $b.Height
  [System.Drawing.Graphics]::FromImage($full).CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
  $full.Save((Join-Path $Out "full-$name.png"))
  if ($r) {
    $rect = New-Object System.Drawing.Rectangle ([int]$r.X), ([int]$r.Y), ([int]$r.Width), ([int]$r.Height)
    $full.Clone($rect, $full.PixelFormat).Save((Join-Path $Out "box-$name.png"))
  }
  $full.Dispose()
}
function Box {
  foreach ($top in $ua::RootElement.FindAll($tree::Children, [System.Windows.Automation.Condition]::TrueCondition)) {
    if ($top.Current.Name -match 'SmartScreen') { return $top }
  }
}
function Words($el) {
  @($el.FindAll($tree::Descendants, [System.Windows.Automation.Condition]::TrueCondition) | ForEach-Object { "$($_.Current.ControlType.ProgrammaticName -replace '^ControlType\.', '')=$($_.Current.Name)" } | Where-Object { $_ -notmatch '=$' })
}
$exe = "$env:USERPROFILE\Downloads\Arcas.exe"
"excel installed: $(Test-Path 'C:\Program Files\Microsoft Office')"
Start-Process explorer.exe -ArgumentList "`"$env:USERPROFILE\Downloads`""
$fold = $null
for ($i = 0; $i -lt 60 -and -not $fold; $i++) {
  Start-Sleep -Seconds 1
  foreach ($top in $ua::RootElement.FindAll($tree::Children, [System.Windows.Automation.Condition]::TrueCondition)) { if ($top.Current.ClassName -eq 'CabinetWClass') { $fold = $top } }
}
if ($fold) { Start-Sleep -Seconds 3; $fr = $fold.Current.BoundingRectangle; "downloads folder: $($fr.X),$($fr.Y) $($fr.Width)x$($fr.Height)"; Words $fold; Shot '0-folder' $fr
  $cl = $null; if ($fold.TryGetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern, [ref]$cl)) { $cl.Close() } }
$t = [Diagnostics.Stopwatch]::StartNew(); $tries = 1
Start-Process explorer.exe -ArgumentList "`"$exe`""
$box = $null
while (-not $box -and $t.Elapsed.TotalSeconds -lt 240) {
  Start-Sleep -Seconds 1
  $box = Box
  if (-not $box -and $tries -lt 3 -and $t.Elapsed.TotalSeconds -gt 60 * $tries) { $tries++; "no box after $([int]$t.Elapsed.TotalSeconds) s, double-clicking again"; Start-Process explorer.exe -ArgumentList "`"$exe`"" }
}
if (-not $box) { Shot 'nobox' $null; throw 'the Windows box never showed' }
Start-Sleep -Seconds 3
$r = $box.Current.BoundingRectangle
"before More info: $($r.X),$($r.Y) $($r.Width)x$($r.Height)"
Words $box
Shot '1-before' $r
$press = New-Object System.Windows.Automation.PropertyCondition($ua::NameProperty, 'More info')
$e = $box.FindFirst($tree::Descendants, $press)
if (-not $e) { throw 'no More info to press' }
$pat = $null
if (-not $e.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pat)) { throw 'More info cannot be pressed' }
$pat.Invoke()
Start-Sleep -Seconds 3
$box = Box; $r = $box.Current.BoundingRectangle
"after More info: $($r.X),$($r.Y) $($r.Width)x$($r.Height)"
Words $box
Shot '2-after' $r
Get-Process CHXSmartScreen, Arcas -ErrorAction SilentlyContinue | Stop-Process -Force
