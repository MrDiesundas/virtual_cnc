@echo off
rem ---------------------------------------------------------------------------
rem Start SolidCraft in remote-control mode with the CNC model.
rem
rem Since 1.6.1 CNC_Control starts solidcraft.exe itself and reads its path from
rem the SOLIDCRAFT_EXE line below (or [solidcraft] exe in cnc_control.ini). It
rem runs this file only when it finds no solidcraft.exe; it then passes the
rem control port as the first argument and the model as the second.
rem You can also double-click it: it then uses port 27878 and the 3-axis model.
rem
rem If SolidCraft is installed somewhere else, change the next line.
rem ---------------------------------------------------------------------------
set "SOLIDCRAFT_EXE=C:\Program Files\SolidCraft\solidcraft.exe"

rem The models lie in nc_machines\optimill_bf20\ next to this batch file.
set "MODEL=%~dp0nc_machines\optimill_bf20\_optimill_bf20_3axis_cpl.sc"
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
