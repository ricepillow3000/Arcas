@echo off
rem Arcas installer. Per user, no elevation, but the account must be an administrator (the C$ share below). Double-click = install or repair. "install.bat /u" = uninstall.
rem Result: Arcas listed in Excel's Add-ins (Shared Folder); engine starts hidden at every logon.
setlocal
cd /d "%~dp0"
rem AH-465: the folder above is searched first, so a tasklist.bat beside this file would run. Every Windows tool is called by full path.
set "S=%SystemRoot%\System32"
set "PYL=%SystemRoot%\py.exe"
if not exist "%PYL%" set "PYL=%LOCALAPPDATA%\Programs\Python\Launcher\py.exe"
if not exist "%PYL%" set "PYL=%LOCALAPPDATA%\Microsoft\WindowsApps\py.exe"
set "ID=a64b585c-34c7-4447-b3ae-9aa8b3294bcf"
set "DEV=HKCU\Software\Microsoft\Office\16.0\WEF\Developer"
set "CAT=HKCU\Software\Microsoft\Office\16.0\WEF\TrustedCatalogs\{3f9a1c2e-7b4d-4e8a-9c61-5d2e8f0b7a13}"
set "RUN=HKCU\Software\Microsoft\Windows\CurrentVersion\Run"
set "AH=%LOCALAPPDATA%\AnomalyHunter"
set "CN=Anomaly Hunter local CA"
set "PY=%~dp0.venv\Scripts\python.exe"
set "PYW=%~dp0.venv\Scripts\pythonw.exe"
set "P=%~dp0frontend"

rem Excel reads the add-in catalog when it starts, so install with Excel closed.
"%S%\tasklist.exe" /fi "imagename eq EXCEL.EXE" 2>nul | "%S%\findstr.exe" /i "EXCEL.EXE" >nul && (echo Close Excel first, then run this again. & pause & exit /b 1)
call :stop
if /i "%~1"=="/u" goto uninstall

echo [1/5] Engine: Python 3.14 + packages (first run takes a few minutes)...
if exist "%PY%" ("%PY%" -c "import sys; sys.exit(sys.version_info[:2] != (3, 14))" || rd /s /q .venv)
if not exist "%PY%" "%PYL%" -3.14 -m venv .venv
if not exist "%PY%" (echo Python 3.14 not found. Install it from python.org, then run this again. & pause & exit /b 1)
"%PY%" -m pip install -q --disable-pip-version-check -e . -c constraints.txt || (echo Package install failed - see above. & pause & exit /b 1)

echo [2/5] HTTPS certificate that only works for 127.0.0.1. Windows asks once - click Yes.
"%PY%" -m anomaly_hunter.server --cert
set RC=%errorlevel%
if not %RC%==0 if not %RC%==3 (echo Certificate step failed. & pause & exit /b 1)
"%S%\certutil.exe" -user -store Root "%CN%" >nul 2>&1 || set RC=3
if %RC%==3 (
    "%S%\certutil.exe" -user -delstore Root "%CN%" >nul 2>&1
    "%S%\certutil.exe" -user -addstore Root "%AH%\ca.pem" >nul || (del "%AH%\cert.pem" & echo Certificate not trusted - click Yes on the Windows prompt. Run this again. & pause & exit /b 1)
)
rem AI help with no key: a kit from John (relay\new-invite.mjs) has this person's invite code next to this file.
rem Saved sealed for this Windows account by the exe's own rule (app.keep_invite): a copy was plain text (AH-130).
if exist "%~dp0invite-code.txt" "%PY%" -c "import pathlib, sys; from anomaly_hunter import app; app.keep_invite(*map(pathlib.Path, sys.argv[1:]))" "%~f0" "%AH%" && echo       AI help: invite code installed - nothing to paste.

echo [3/5] Listing Arcas in Excel (Add-ins, Shared Folder)...
rem A trusted catalog is a real install: survives restarts, reopens with saved workbooks.
rem (The old "developer" registry entry is debug-only - Office drops it from saved workbooks.)
rem Catalogs must be a share path, so use this PC's own admin share: \\localhost\C$\...\frontend
"%S%\reg.exe" delete "%DEV%" /v %ID% /f >nul 2>&1
"%S%\reg.exe" delete "%DEV%\%ID%" /f >nul 2>&1
set "UNC=\\localhost\%P:~0,1%$%P:~2%"
rem The message says it in plain words (AH-135); the share's path and the rarer cause go to the log for whoever helps
if not exist "%UNC%\manifest.xml" (echo Arcas could not finish. Your Windows account is not an administrator on this PC. Ask the person who looks after your computers to install it for you. & >>"%AH%\server.log" echo Install stopped: cannot reach %UNC%. The account is not an administrator on this PC, or the C$ admin share is off. & pause & exit /b 1)
"%S%\reg.exe" add "%CAT%" /v Id /t REG_SZ /d "{3f9a1c2e-7b4d-4e8a-9c61-5d2e8f0b7a13}" /f >nul
"%S%\reg.exe" add "%CAT%" /v Url /t REG_SZ /d "%UNC%" /f >nul
"%S%\reg.exe" add "%CAT%" /v Flags /t REG_DWORD /d 1 /f >nul
rem Never clear Excel's add-in cache (...\Office\16.0\Wef) here: it is also where Excel remembers that you clicked
rem Add, so a repair would drop Anomaly Hunter (and any other added add-in) from the ribbon. The pane's code is served
rem fresh every time; only a manifest.xml change needs that cache cleared (Excel closed), then Add again.

rem Power BI: double-click powerbi\anomaly-hunter.pbids (the sheet) or anomaly-hunter-flags.pbids (its flagged rows).
rem Each opens the file every scan overwrites (this PC's path), written by the same code as AnomalyHunter.exe's.
"%PY%" -m anomaly_hunter.powerbi "%AH%" powerbi || (echo Power BI file step failed. & pause & exit /b 1)

echo [4/5] Engine starts hidden at every logon...
rem AH-465: delayed !PYW! so a & in the install path stays inside the Run value (cmd reads a backslash-quote as a closing quote)
setlocal EnableDelayedExpansion
"%S%\reg.exe" add "%RUN%" /v AnomalyHunter /t REG_SZ /d "\"!PYW!\" -m anomaly_hunter.server" /f >nul
endlocal
start "" "%PYW%" -m anomaly_hunter.server

echo [5/5] Checking the engine answers over trusted HTTPS...
set N=0
:wait
"%SystemRoot%\System32\curl.exe" -s -f --ssl-no-revoke https://127.0.0.1:5055/health 2>nul | "%S%\findstr.exe" "status" >nul && goto up
set /a N+=1
if %N% geq 60 (echo Engine did not answer. Log: "%AH%\server.log" & pause & exit /b 1)
"%S%\ping.exe" -n 2 127.0.0.1 >nul
goto wait
:up
echo.
echo Installed. First install only - in Excel: Home ^> Add-ins ^> More Add-ins ^> SHARED FOLDER ^> Arcas ^> Add.
echo After that: Arcas button in every workbook, survives restarts, scanned workbooks reopen with it.
set "XL="
for /f "skip=2 tokens=2*" %%a in ('""%S%\reg.exe" query "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\excel.exe" /ve 2>nul"') do set "XL=%%b"
if defined XL set "XL=%XL:"=%"
if defined XL start "" "%XL%"
pause
exit /b 0

:uninstall
"%S%\reg.exe" delete "%RUN%" /v AnomalyHunter /f >nul 2>&1
"%S%\reg.exe" delete "%DEV%" /v %ID% /f >nul 2>&1
"%S%\reg.exe" delete "%DEV%\%ID%" /f >nul 2>&1
"%S%\reg.exe" delete "%CAT%" /f >nul 2>&1
"%S%\certutil.exe" -user -delstore Root "%CN%" >nul 2>&1
rd /s /q "%AH%" 2>nul
rd /s /q "%LOCALAPPDATA%\Microsoft\Office\16.0\Wef" 2>nul
echo Uninstalled. Delete this folder to remove the files too.
pause
exit /b 0

:stop
rem kill a running engine so it restarts on the fresh install
"%S%\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command "Get-CimInstance Win32_Process | ? { $_.Name -in 'pythonw.exe','python.exe' -and $_.CommandLine -match 'anomaly_hunter' } | %% { Stop-Process -Id $_.ProcessId -Force }"
exit /b 0
