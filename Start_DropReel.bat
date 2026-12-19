@echo off
cd /d "%~dp0"

if not exist "server.py" (
    echo [FEHLER] "server.py" wurde in diesem Ordner nicht gefunden!
    echo Pruefe im Explorer, ob die Datei heimlich "server.py.txt" heisst.
    echo.
    pause
    exit /b 1
)

py --version >nul 2>nul
if %errorlevel%==0 (
    py server.py
    goto :done
)

python --version >nul 2>nul
if %errorlevel%==0 (
    python server.py
    goto :done
)

echo [FEHLER] Python wurde nicht gefunden.
echo Installiere Python von python.org (wichtig: Haken bei "Add Python to PATH" setzen).

:done
echo.
pause