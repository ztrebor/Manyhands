@echo off
rem Start Manyhands on Windows: find a Python that is new enough, then open the page.
rem Words after the name of this file are handed on, for example:  "Start Manyhands.bat" look
setlocal EnableExtensions DisableDelayedExpansion
title Manyhands
rem File names the person gives are meant from the folder where the person is.
set "MANYHANDS_FROM=%CD%"
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"

call :find
if defined PY goto run

echo Manyhands needs Python 3.9 or newer, and this computer has none yet.
echo Python is free and comes from python.org.
where winget >nul 2>nul || goto byhand
echo.
choice /c YN /m "Install Python now with the installer of Windows (winget)"
if errorlevel 2 goto byhand
winget install --exact --id Python.Python.3.14 --scope user
call :find
if defined PY goto run

:byhand
echo.
echo Get Python from https://www.python.org/downloads/ and then start this file again.
pause
exit /b 1

:run
%PY% -m manyhands %*
set "CODE=%errorlevel%"
if not "%CODE%"=="0" pause
exit /b %CODE%

:find
set "PY="
for %%C in ("py -3" "python" "python3") do if not defined PY call :try %%~C
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*" "%ProgramFiles%\Python3*") do if not defined PY call :try "%%~D\python.exe"
exit /b 0

:try
rem The python.exe that only opens the Microsoft Store ends with an error here, so it is passed over.
%* -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul
if not errorlevel 1 set PY=%*
exit /b 0
