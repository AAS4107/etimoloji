@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python bulunamadi. python.org adresinden 3.11 veya 3.12 kurun ^(Add Python to PATH kutusunu isaretleyin^).
  pause
  exit /b
)
python -m pip install --quiet -r requirements.txt
python main.py
if errorlevel 1 pause
