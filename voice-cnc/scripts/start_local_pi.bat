@echo off
cd /d "%~dp0\.."
if not exist ".venv\Scripts\python.exe" (
    echo [HATA] .venv bulunamadi.
    pause
    exit /b 1
)
echo ======================================================
echo  Raspberry Pi CNC Ajani (Lokal Test Modu)
echo  Hedef Sunucu: ws://127.0.0.1:8000/ws/pi
echo ======================================================
".venv\Scripts\python.exe" -m pi_agent.agent
pause
