param([string]$Out)
Add-Type -AssemblyName System.Windows.Forms, System.Drawing, UIAutomationClient, UIAutomationTypes
Add-Type -TypeDefinition 'using System.Runtime.InteropServices; public static class Dpi { [DllImport("user32.dll")] public static extern bool SetProcessDPIAware(); [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y); [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint x, uint y, uint d, int e); }'
[void][Dpi]::SetProcessDPIAware()
New-Item -ItemType Directory -Force $Out | Out-Null
$ua = [System.Windows.Automation.AutomationElement]; $tree = [System.Windows.Automation.TreeScope]
$any = [System.Windows.Automation.Condition]::TrueCondition
function Grab {
  $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
  $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
  [System.Drawing.Graphics]::FromImage($bmp).CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
  $bmp
}
function Save($bmp, $name, $r) {
  if ($r) { $bmp.Clone((New-Object System.Drawing.Rectangle $r.X, $r.Y, $r.W, $r.H), $bmp.PixelFormat).Save((Join-Path $Out "box-$name.png")) } else { $bmp.Save((Join-Path $Out "full-$name.png")) }
}
function BlueBox($bmp) {
  $rows = @{}; $cols = @{}
  for ($y = 0; $y -lt $bmp.Height; $y += 2) { for ($x = 0; $x -lt $bmp.Width; $x += 2) {
    $c = $bmp.GetPixel($x, $y)
    if ($c.R -le 2 -and $c.G -ge 101 -and $c.G -le 105 -and $c.B -ge 190 -and $c.B -le 194) { $rows[$y] = 1 + $rows[$y]; $cols[$x] = 1 + $cols[$x] } } }
  $ys = @($rows.Keys | Where-Object { $rows[$_] -ge 120 } | Sort-Object); $xs = @($cols.Keys | Where-Object { $cols[$_] -ge 120 } | Sort-Object)
  if ($ys.Count -gt 100 -and $xs.Count -gt 100) { @{ X = [int]$xs[0]; Y = [int]$ys[0] - 1; W = [int]($xs[-1] - $xs[0] + 2); H = [int]($ys[-1] - $ys[0] + 2) } }
}
function WhiteButtons($bmp, $r) {
  $cols = @()
  for ($x = $r.X; $x -lt $r.X + $r.W; $x++) {
    $n = 0; for ($y = $r.Y + $r.H - 70; $y -lt $r.Y + $r.H - 10; $y += 2) { $c = $bmp.GetPixel($x, $y); if ($c.R -gt 240 -and $c.G -gt 240 -and $c.B -gt 240) { $n++ } }
    $cols += ($n -gt 10)
  }
  $found = @(); $start = -1
  for ($i = 0; $i -le $cols.Count; $i++) {
    if ($i -lt $cols.Count -and $cols[$i]) { if ($start -lt 0) { $start = $i } } elseif ($start -ge 0) { if ($i - $start -gt 30) { $found += , @($start, $i - $start) }; $start = -1 }
  }
  $found
}
function Click($x, $y) { [void][Dpi]::SetCursorPos($x, $y); Start-Sleep -Milliseconds 400; [Dpi]::mouse_event(2, 0, 0, 0, 0); [Dpi]::mouse_event(4, 0, 0, 0, 0) }
$exe = "$env:USERPROFILE\Downloads\Arcas.exe"
"excel installed: $(Test-Path 'C:\Program Files\Microsoft Office')"
$t = [Diagnostics.Stopwatch]::StartNew(); $tries = 1; $box = $null
Start-Process explorer.exe -ArgumentList "`"$exe`""
while (-not $box -and $t.Elapsed.TotalSeconds -lt 200) {
  Start-Sleep -Seconds 2
  $bmp = Grab; $box = BlueBox $bmp
  if (-not $box) { $bmp.Dispose(); if ($tries -lt 4 -and $t.Elapsed.TotalSeconds -gt 50 * $tries) { $tries++; "no box after $([int]$t.Elapsed.TotalSeconds) s, double-clicking again"; Start-Process explorer.exe -ArgumentList "`"$exe`"" } }
}
if (-not $box) { Save (Grab) 'nobox' $null; throw 'the Windows box never showed' }
Start-Sleep -Seconds 3
$bmp = Grab; $box = BlueBox $bmp
"before More info: $($box.X),$($box.Y) $($box.W)x$($box.H)"
Save $bmp '1-warning' $box; Save $bmp 'full-1' $null
$bmp.Dispose()
Click ($box.X + 50) ($box.Y + 128)
Start-Sleep -Seconds 4
$bmp = Grab; $box = BlueBox $bmp
"after More info: $($box.X),$($box.Y) $($box.W)x$($box.H)"
Save $bmp '2-runanyway' $box; Save $bmp 'full-2' $null
$btn = WhiteButtons $bmp $box
"white buttons (x offset, width) in the bottom strip: $(($btn | ForEach-Object { $_ -join ',' }) -join ' | ')"
$bmp.Dispose()
if ($btn.Count -ge 1) { Click ($box.X + $btn[0][0] + [int]($btn[0][1] / 2)) ($box.Y + $box.H - 40) }
$cert = $null
for ($i = 0; $i -lt 90 -and -not $cert; $i++) { Start-Sleep -Seconds 1; foreach ($top in $ua::RootElement.FindAll($tree::Children, $any)) { if ($top.Current.Name -eq 'Security Warning') { $cert = $top } } }
if ($cert) {
  Start-Sleep -Seconds 2; $r = $cert.Current.BoundingRectangle; "certificate box: $($r.X),$($r.Y) $($r.Width)x$($r.Height)"
  $yes = $cert.FindFirst($tree::Descendants, (New-Object System.Windows.Automation.PropertyCondition($ua::NameProperty, 'Yes')))
  if ($yes) { $y = $yes.Current.BoundingRectangle; "yes button: x=$([int]($y.X - $r.X)) y=$([int]($y.Y - $r.Y)) w=$([int]$y.Width) h=$([int]$y.Height)" }
  $bmp = Grab; Save $bmp '3-certificate' @{ X = [int]$r.X; Y = [int]$r.Y; W = [int]$r.Width; H = [int]$r.Height }; Save $bmp 'full-3' $null; $bmp.Dispose()
} else { Save (Grab) 'nocert' $null }
Get-Process Arcas, certutil, CHXSmartScreen -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 2
Start-Process explorer.exe -ArgumentList "`"$env:USERPROFILE\Downloads`""
$fold = $null
for ($i = 0; $i -lt 60 -and -not $fold; $i++) {
  Start-Sleep -Seconds 1
  foreach ($top in $ua::RootElement.FindAll($tree::Children, $any)) { if ($top.Current.ClassName -eq 'CabinetWClass') { $fold = $top } }
}
if ($fold) { Start-Sleep -Seconds 3; $fr = $fold.Current.BoundingRectangle; "downloads folder: $($fr.X),$($fr.Y) $($fr.Width)x$($fr.Height)"; $bmp = Grab; Save $bmp '0-folder' @{ X = [int]$fr.X; Y = [int]$fr.Y; W = [int]$fr.Width; H = [int]$fr.Height }; Save $bmp 'full-0' $null; $bmp.Dispose() }
