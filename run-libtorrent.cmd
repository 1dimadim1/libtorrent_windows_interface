@echo off
setlocal
cd /d "%~dp0" || goto failed

if not exist ".venv\Scripts\python.exe" (
    python -c "import sys, struct; sys.exit(sys.version_info[:2] != (3, 10) or struct.calcsize('P') != 8)"
    if errorlevel 1 (
        echo Python 3.10 64-bit must be available as python.
        goto failed
    )
    python -m venv .venv || goto failed
)

set "VENV_PYTHON=.venv\Scripts\python.exe"
"%VENV_PYTHON%" -c "import libtorrent" >nul 2>&1
if errorlevel 1 (
    if exist ".\libtorrent-2.1.3-cp310-cp310-win_amd64.whl" (
        "%VENV_PYTHON%" -m pip install --no-index --disable-pip-version-check ".\libtorrent-2.1.3-cp310-cp310-win_amd64.whl" || goto failed
    ) else (
        "%VENV_PYTHON%" -m pip install --only-binary=:all: --disable-pip-version-check libtorrent==2.1.3 || goto failed
    )
)

"%VENV_PYTHON%" "%~dp0torrent-client.py" || goto failed
exit /b 0

:failed
echo Failed to start the torrent client. See the output above.
pause
exit /b 1
