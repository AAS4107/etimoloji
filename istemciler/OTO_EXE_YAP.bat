@echo off
chcp 65001 >nul
title Etimokart - Tam Otomatik EXE Uretimi
cd /d "%~dp0"
set "PY="
py -3.12 --version >nul 2>nul && set "PY=py -3.12"
if not defined PY ( py -3.11 --version >nul 2>nul && set "PY=py -3.11" )
if not defined PY ( where py >nul 2>nul && set "PY=py -3" )
if not defined PY ( where python >nul 2>nul && set "PY=python" )
if not defined PY (
  echo Python bulunamadi, otomatik kuruluyor ^(winget^)...
  winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
  if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set "PY="%LocalAppData%\Programs\Python\Python312\python.exe""
)
if not defined PY (
  echo.
  echo Python kurulamadi. python.org adresinden Python 3.12 kurup ^("Add Python to PATH" isaretli^) bu dosyayi tekrar calistirin.
  pause
  exit /b 1
)
%PY% exe_olustur.py %*
echo.
if errorlevel 1 ( echo HATA olustu. Ayrinti: %USERPROFILE%\Etimokart_Sistem\kayitlar\hata.txt ) else ( echo Bitti. Dosyalar: %USERPROFILE%\Etimokart_Sistem\cikti )
pause
