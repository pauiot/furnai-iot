@echo off
cd /d "%~dp0\.."
if not exist ".venv\Scripts\python.exe" (
    echo [HATA] .venv bulunamadi.
    pause
    exit /b 1
)
echo ======================================================
echo  Hetzner CNC Sunucusu (Lokal Test Modu)
echo  Tarayicidan acin: http://localhost:8000
echo ======================================================
".venv\Scripts\python.exe" -m uvicorn server.main:app --host 0.0.0.0 --port 8000
pause
