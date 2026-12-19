@echo off
cd /d "%~dp0"
echo ======================================================
echo   DropReel — Build Standalone DropReel.exe
echo ======================================================

if not exist "server.py" (
    echo [FEHLER] server.py fehlt in diesem Ordner!
    pause
    exit /b 1
)
if not exist "index.html" (
    echo [FEHLER] index.html fehlt in diesem Ordner!
    pause
    exit /b 1
)

set "PYCMD="
py --version >nul 2>nul && set "PYCMD=py"
if "%PYCMD%"=="" (
    python --version >nul 2>nul && set "PYCMD=python"
)
if "%PYCMD%"=="" (
    echo [FEHLER] Python wurde nicht gefunden.
    pause
    exit /b 1
)

echo [1/2] Pruefe / installiere PyInstaller...
%PYCMD% -m pip install --upgrade pyinstaller

echo.
echo [2/2] Erstelle DropReel.exe (alle Originaldateien bleiben erhalten)...
%PYCMD% -m PyInstaller --noconfirm --onefile --add-data "index.html;." --name DropReel server.py

echo.
if exist "dist\DropReel.exe" (
    echo ======================================================
    echo   FERTIG! Deine EXE liegt hier:
    echo   %CD%\dist\DropReel.exe
    echo.
    echo   Du kannst DropReel.exe in jeden beliebigen Ordner
    echo   kopieren oder an Freunde weitergeben. Beim ersten
    echo   Start laedt sie yt-dlp und FFmpeg automatisch nach.
    echo ======================================================
) else (
    echo [FEHLER] Erstellen fehlgeschlagen. Siehe Meldung oben.
)
echo.
pause