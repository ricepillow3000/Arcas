param(
  [Parameter(Mandatory)][string]$Out,
  [ValidateSet('shipped', 'pre11')][string]$Form = 'shipped'
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
New-Item -ItemType Directory -Force $Out | Out-Null
$log = Join-Path $Out 'evidence.log'
$script:failed = @()
function Say($m) { Write-Host "$m"; Add-Content -Path $log -Value "$m" }
function Check($ok, $label, $ev) {
  Say "$(if ($ok) { 'PASS' } else { 'FAIL' })  $label  <- $ev"
  if (-not $ok) { $script:failed += $label }
}
function WaitFor([int]$sec, [scriptblock]$cond) {
  $t = [Diagnostics.Stopwatch]::StartNew()
  while ($t.Elapsed.TotalSeconds -lt $sec) { if (& $cond) { return $true }; Start-Sleep -Milliseconds 500 }
  return [bool](& $cond)
}

$catRoot = 'HKCU:\Software\Microsoft\Office\16.0\WEF\TrustedCatalogs'
$runKeys = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run', 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run', 'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run'
$guid = [regex]::Match((Get-Content (Join-Path $root 'packaging\store\AppxManifest.xml') -Raw), 'TrustedCatalogs\\(\{[0-9a-f-]{36}\})').Groups[1].Value
$name = 'ArcasStoreProof'

function Snapshot {
  [pscustomobject]@{
    certs = @(Get-ChildItem Cert:\CurrentUser, Cert:\LocalMachine -Recurse | Where-Object { $_.Thumbprint } | ForEach-Object { "$($_.PSParentPath -replace '^.*::', '')\$($_.Thumbprint)" } | Sort-Object)
    run = @(& { foreach ($k in $runKeys) { $p = Get-ItemProperty $k -ErrorAction SilentlyContinue; if ($p) { $p.PSObject.Properties | Where-Object { $_.Name -notmatch '^PS' } | ForEach-Object { "$k $($_.Name)=$($_.Value)" } } } } | Sort-Object)
    catalogs = @(Get-ChildItem $catRoot -ErrorAction SilentlyContinue | ForEach-Object { $_.PSChildName })
    listeners = @(Get-NetTCPConnection -State Listen | ForEach-Object { "$($_.LocalAddress):$($_.LocalPort)" } | Sort-Object -Unique)
  }
}

function Footprint {
  [pscustomobject]@{
    keys = @(Get-ChildItem 'HKCU:\Software' -Recurse -ErrorAction SilentlyContinue | ForEach-Object { $_.Name } | Sort-Object)
    local = @(Get-ChildItem $env:LOCALAPPDATA -Force -ErrorAction SilentlyContinue | ForEach-Object { $_.Name } | Sort-Object)
  }
}

Say "runner: $((Get-CimInstance Win32_OperatingSystem).Caption) $((Get-CimInstance Win32_OperatingSystem).Version)"
$mk = @'
$c = New-SelfSignedCertificate -Type Custom -Subject 'CN=ArcasStoreProof' -KeyUsage DigitalSignature -FriendlyName 'ArcasStoreProof' -CertStoreLocation 'Cert:\CurrentUser\My' -TextExtension @('2.5.29.37={text}1.3.6.1.5.5.7.3.3', '2.5.29.19={text}')
Export-Certificate -Cert $c -FilePath "$env:OUT\test.cer" | Out-Null
Export-PfxCertificate -Cert $c -FilePath "$env:OUT\test.pfx" -Password (ConvertTo-SecureString -AsPlainText -Force 'test-only') | Out-Null
Import-Certificate -FilePath "$env:OUT\test.cer" -CertStoreLocation Cert:\LocalMachine\TrustedPeople | Out-Null
'@
$env:OUT = $Out
Set-Content (Join-Path $Out 'mk-cert.ps1') $mk
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Out 'mk-cert.ps1')
if (-not (Test-Path "$Out\test.pfx")) { throw 'test certificate was not made' }

$extra = @{}
if ($Form -eq 'pre11') { $extra.Pre11Only = $true }
& (Join-Path $PSScriptRoot 'build.ps1') -Name $name -Publisher 'CN=ArcasStoreProof' -Out "$Out\build" -Pfx "$Out\test.pfx" -PfxPassword 'test-only' @extra
Say "manifest form: $Form (pre11 = only the whole-package switches Windows 10 reads; shipped = those plus the one-key, one-folder lists Windows 11 reads)"
Say "properties: $(([xml](Get-Content "$Out\build\stage\AppxManifest.xml" -Raw)).Package.Properties.ChildNodes.LocalName -join ', ')"
$msix = "$Out\build\Arcas.msix"
Say "package: $((Get-Item $msix).Length) bytes"

$before = Snapshot
Say "before: catalogs=$($before.catalogs.Count) certs=$($before.certs.Count) run values=$($before.run.Count) listeners=$($before.listeners.Count) key $guid exists=$(Test-Path "$catRoot\$guid") folder $env:LOCALAPPDATA\Arcas exists=$(Test-Path "$env:LOCALAPPDATA\Arcas")"

Add-AppxPackage -Path $msix -ErrorAction Stop
$pkg = Get-AppxPackage -Name $name
$fam = $pkg.PackageFamilyName
Say "installed $($pkg.PackageFullName) at $($pkg.InstallLocation)"
$held = @(Get-ChildItem $pkg.InstallLocation -Recurse -File | ForEach-Object { $_.FullName.Substring($pkg.InstallLocation.Length + 1) } | Sort-Object)
Say "package files: $($held -join ', ')"

$mid = Footprint
Invoke-CommandInDesktopPackage -PackageFamilyName $fam -AppId Arcas -Command "$($pkg.InstallLocation)\Arcas.exe" -Args quiet -PreventBreakaway -ErrorAction Stop
$done = WaitFor 90 { (Test-Path "$catRoot\$guid") -and -not (Get-Process Arcas -ErrorAction SilentlyContinue) }
Check $done 'Arcas ran once and ended' "key present=$(Test-Path "$catRoot\$guid"), Arcas processes=$(@(Get-Process Arcas -ErrorAction SilentlyContinue).Count)"

$after = Snapshot
$end = Footprint
$catalogKey = "HKEY_CURRENT_USER\Software\Microsoft\Office\16.0\WEF\TrustedCatalogs\$guid"
$newKeys = @($end.keys | Where-Object { $mid.keys -notcontains $_ })
$windowsOwn = @($newKeys | Where-Object { $_ -like "*$fam*" -or $_ -eq 'HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\AAD' })
Say "Windows' own bookkeeping when any packaged app starts (named after the package, plus its AAD key), not written by Arcas: $($windowsOwn.Count) keys"
$strayKeys = @($newKeys | Where-Object { $windowsOwn -notcontains $_ -and $_ -ne $catalogKey -and -not $catalogKey.StartsWith("$_\") })
Check ($strayKeys.Count -eq 0 -and ($newKeys -contains $catalogKey) -and @($mid.keys | Where-Object { $end.keys -notcontains $_ }).Count -eq 0) 'Apart from Windows own bookkeeping for the package, Arcas added only the catalog key under HKCU\Software and removed nothing' "keys under HKCU\Software: $($mid.keys.Count) -> $($end.keys.Count); stray: $($strayKeys -join '; ')"
$newLocal = @($end.local | Where-Object { $mid.local -notcontains $_ })
Check ($newLocal.Count -eq 1 -and $newLocal[0] -eq 'Arcas' -and @($mid.local | Where-Object { $end.local -notcontains $_ }).Count -eq 0) 'Arcas added only the Arcas folder to %LOCALAPPDATA% and removed nothing' "entries: $($mid.local.Count) -> $($end.local.Count); new: $($newLocal -join '; ')"
$newCatalogs = @($after.catalogs | Where-Object { $before.catalogs -notcontains $_ })
Check ($newCatalogs.Count -eq 1 -and $newCatalogs[0] -eq $guid) 'exactly one new trusted catalog, the one the manifest names' "new: $($newCatalogs -join ', ')"
$k = Get-ItemProperty "$catRoot\$guid" -ErrorAction SilentlyContinue
$props = @($k.PSObject.Properties | Where-Object { $_.Name -notmatch '^PS' } | ForEach-Object { $_.Name } | Sort-Object)
Check (($props -join ',') -eq 'Flags,Id,Url') 'the key holds Id, Url and Flags and no other value' "values: $($props -join ', ')"
Check ($k.Id -eq $guid -and $k.Flags -eq 1) 'Id is the catalog and Flags is 1' "Id=$($k.Id) Flags=$($k.Flags)"
Check ($k.Url -match '^\\\\localhost\\[A-Za-z]\$\\.+\\Arcas\\addin$') 'Url is this PC share path of the Arcas\addin folder' "Url=$($k.Url)"
Check (Test-Path -LiteralPath $k.Url) 'Excel can open that folder' "exists=$(Test-Path -LiteralPath $k.Url)"
$files = @(Get-ChildItem -LiteralPath $k.Url -File -Force)
Check ($files.Count -eq 1 -and $files[0].Name -eq 'arcas.xml') 'the folder holds exactly arcas.xml' "files: $(($files | ForEach-Object { $_.Name }) -join ', ')"
$repo = (Get-FileHash (Join-Path $root 'site\arcas.xml') -Algorithm SHA256).Hash
$there = (Get-FileHash -LiteralPath (Join-Path $k.Url 'arcas.xml') -Algorithm SHA256).Hash
$pack = (Get-FileHash "$($pkg.InstallLocation)\addin\arcas.xml" -Algorithm SHA256).Hash
Check ($repo -eq $there -and $repo -eq $pack) 'the folder file, the package file and the website file are the same bytes' "site=$repo folder=$there package=$pack"
Check (@($after.certs | Where-Object { $before.certs -notcontains $_ }).Count -eq 0) 'no certificate landed in any store' "new: $(($after.certs | Where-Object { $before.certs -notcontains $_ }) -join ', ')"
Check (@($after.run | Where-Object { $before.run -notcontains $_ }).Count -eq 0) 'no Run value landed' "new: $(($after.run | Where-Object { $before.run -notcontains $_ }) -join ', ')"
$mine = @(Get-NetTCPConnection -State Listen | Where-Object { (Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).Name -eq 'Arcas' })
Check ($mine.Count -eq 0) 'Arcas listens on no port' "Arcas listeners: $($mine.Count); ports that appeared on the PC: $(($after.listeners | Where-Object { $before.listeners -notcontains $_ }) -join ', ')"

Remove-AppxPackage -Package $pkg.PackageFullName -ErrorAction Stop
$left = Get-ItemProperty "$catRoot\$guid" -ErrorAction SilentlyContinue
$gone = Snapshot
Say "after uninstall: package listed=$([bool](Get-AppxPackage -Name $name)); package data folder exists=$(Test-Path "$env:LOCALAPPDATA\Packages\$fam")"
Say "left behind: catalog key exists=$([bool]$left) Url=$($left.Url); folder $env:LOCALAPPDATA\Arcas files: $((Get-ChildItem "$env:LOCALAPPDATA\Arcas" -Recurse -File -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName.Substring($env:LOCALAPPDATA.Length + 1) }) -join ', ')"
Say "after uninstall, new certificates: $(@($gone.certs | Where-Object { $before.certs -notcontains $_ }).Count); new Run values: $(@($gone.run | Where-Object { $before.run -notcontains $_ }).Count)"

Add-Content -Path $env:GITHUB_STEP_SUMMARY -Value (@("## AH-276: the Store package on a fresh PC ($Form)", '```') + (Get-Content $log) + '```') -Encoding utf8
Remove-Item "$Out\test.pfx", "$Out\test.cer", "$Out\mk-cert.ps1" -Force -ErrorAction SilentlyContinue
if ($script:failed) { throw "failed: $($script:failed -join '; ')" }
