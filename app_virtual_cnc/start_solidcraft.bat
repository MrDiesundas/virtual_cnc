@echo off
rem ---------------------------------------------------------------------------
rem Start SolidCraft in remote-control mode with the CNC model.
rem
rem CNC_Control calls this file when you click "Start / Connect SolidCraft" and
rem no SolidCraft is running yet. It passes the control port as the first
rem argument and the model ([machine] model in cnc_settings_3axis.ini or _5axis.ini) as the second.
rem You can also double-click it: it then uses port 27878 and optimill_f20_cpl.sc.
rem
rem If SolidCraft is installed somewhere else, change the next line.
rem ---------------------------------------------------------------------------
set "SOLIDCRAFT_EXE=C:\Program Files\SolidCraft\solidcraft.exe"

rem The model lies next to this batch file.
set "MODEL=%~dp0optimill_f20_cpl.sc"
if not "%~2"=="" set "MODEL=%~2"

set "PORT=%~1"
if "%PORT%"=="" set "PORT=27878"

if not exist "%SOLIDCRAFT_EXE%" (
    echo SolidCraft not found: "%SOLIDCRAFT_EXE%"
    echo Edit SOLIDCRAFT_EXE in "%~f0".
    exit /b 2
)
if not exist "%MODEL%" (
    echo Model not found: "%MODEL%"
    exit /b 3
)

rem "start" returns at once and leaves SolidCraft running on its own
rem (its output goes to nul, so it does not hold this script's output open).
start "" "%SOLIDCRAFT_EXE%" --control %PORT% "%MODEL%" >nul 2>&1
exit /b 0
