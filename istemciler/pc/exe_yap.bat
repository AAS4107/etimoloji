@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python bulunamadi. python.org adresinden 3.12 kurun ^(Add Python to PATH kutusunu isaretleyin^).
  pause
  exit /b
)
python -m pip install --upgrade pip pyinstaller "kivy[base]" certifi
pyinstaller --noconfirm --onefile --windowed --name Etimokart --collect-all kivy --collect-data certifi main.py
echo.
echo Bitti. EXE dosyasi: %~dp0dist\Etimokart.exe
pause
