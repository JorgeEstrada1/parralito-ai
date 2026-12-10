@echo off
chcp 65001 >nul
title Oficina EL PARRALITO AI
cd /d "%~dp0"

rem Entorno de Python del proyecto (carpeta superior) o uno local
set "VENV=%~dp0..\.venv"
if not exist "%VENV%\Scripts\python.exe" set "VENV=%~dp0.venv"
if not exist "%VENV%\Scripts\python.exe" (
  echo Creando entorno de Python...
  python -m venv "%VENV%"
)
call "%VENV%\Scripts\activate.bat"

echo Verificando dependencias...
python -m pip install -q -r requirements.txt

echo.
echo =====================================================
echo   OFICINA EL PARRALITO AI
echo   En esta PC:   http://127.0.0.1:8000
echo   En tu celular (mismo Wi-Fi), prueba estas direcciones:
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4"') do (
  for /f "tokens=* delims= " %%b in ("%%a") do echo      http://%%b:8000
)
echo.
echo   Sin contrasena: usala solo en tu Wi-Fi de casa.
echo   Para apagarla, cierra esta ventana o pulsa Ctrl+C.
echo =====================================================
echo.
python -m uvicorn main:app --host 0.0.0.0 --port 8000
echo.
echo El servidor se detuvo.
pause
