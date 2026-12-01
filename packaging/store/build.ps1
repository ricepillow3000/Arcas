param(
  [Parameter(Mandatory)][string]$Name,
  [Parameter(Mandatory)][string]$Publisher,
  [Parameter(Mandatory)][string]$Out,
  [string]$Pfx,
  [string]$PfxPassword
)
$ErrorActionPreference = 'Stop'
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$kit = Get-ChildItem 'C:\Program Files (x86)\Windows Kits\10\bin\*\x64\makeappx.exe' |
  Sort-Object { [version](Split-Path (Split-Path $_.DirectoryName -Parent) -Leaf) } -Descending | Select-Object -First 1
$csc = Join-Path $env:windir 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
Write-Host "makeappx: $($kit.FullName)"
Write-Host "csc: $csc $((Get-Item $csc).VersionInfo.FileVersion)"

$stage = Join-Path $Out 'stage'
Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $Out | Out-Null
python (Join-Path $root 'tools\store_stage.py') $stage --name $Name --publisher $Publisher
if ($LASTEXITCODE) { throw 'store_stage.py failed' }

& $csc /nologo /target:winexe /out:"$stage\Arcas.exe" /reference:System.Windows.Forms.dll (Join-Path $PSScriptRoot 'Arcas.cs')
if ($LASTEXITCODE) { throw 'csc failed' }

Add-Type -AssemblyName System.Drawing
New-Item -ItemType Directory -Force "$stage\Assets" | Out-Null
$crest = [Drawing.Image]::FromFile((Join-Path $root 'site\assets\crest4-512.png'))
foreach ($a in @(@('StoreLogo', 50), @('Square44x44Logo', 44), @('Square150x150Logo', 150))) {
  $bmp = New-Object Drawing.Bitmap $a[1], $a[1]
  $g = [Drawing.Graphics]::FromImage($bmp)
  $g.InterpolationMode = 'HighQualityBicubic'
  $g.DrawImage($crest, 0, 0, $a[1], $a[1])
  $g.Dispose()
  $bmp.Save("$stage\Assets\$($a[0]).png", [Drawing.Imaging.ImageFormat]::Png)
  $bmp.Dispose()
}
$crest.Dispose()

$msix = Join-Path $Out 'Arcas.msix'
& $kit.FullName pack /d $stage /p $msix /o
if ($LASTEXITCODE) { throw 'makeappx failed' }
if ($Pfx) {
  & (Join-Path $kit.DirectoryName 'signtool.exe') sign /fd SHA256 /f $Pfx /p $PfxPassword $msix
  if ($LASTEXITCODE) { throw 'signtool failed' }
}
Write-Host "Arcas.msix: $((Get-Item $msix).Length) bytes"
