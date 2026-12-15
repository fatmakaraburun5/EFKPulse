@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title EFKPulse

set "VENV=%~dp0.venv"
set "PYEXE=%VENV%\Scripts\python.exe"
set "PYWEXE=%VENV%\Scripts\pythonw.exe"

if not exist "%PYEXE%" (
    echo [EFKPulse] Ilk kurulum: sanal ortam hazirlaniyor...
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3 -m venv "%VENV%"
    ) else (
        python -m venv "%VENV%"
    )
    if not exist "%PYEXE%" (
        echo.
        echo [EFKPulse] Python 3 bulunamadi.
        echo Lutfen https://www.python.org/downloads/ adresinden Python 3.10+ kurun
        echo ve kurulumda "Add python.exe to PATH" secenegini isaretleyin.
        echo.
        pause
        exit /b 1
    )
    echo [EFKPulse] pip guncelleniyor...
    "%PYEXE%" -m pip install --upgrade pip --disable-pip-version-check -q
)

"%PYEXE%" -c "import webview, psutil, PIL, uiautomation" >nul 2>nul
if errorlevel 1 (
    echo [EFKPulse] Gerekli paketler yukleniyor: pywebview, psutil, Pillow, uiautomation...
    "%PYEXE%" -m pip install -r "%~dp0requirements.txt" --disable-pip-version-check -q
    if errorlevel 1 (
        echo.
        echo [EFKPulse] Paket kurulumu tamamlanamadi.
        echo Internet baglantinizi kontrol edip tekrar deneyin.
        echo.
        pause
        exit /b 1
    )
)

if "%~1"=="" (
    if exist "%PYWEXE%" (
        start "" "%PYWEXE%" "%~dp0app.py"
    ) else (
        start "" "%PYEXE%" "%~dp0app.py"
    )
    exit /b 0
)

"%PYEXE%" "%~dp0app.py" %*
exit /b %errorlevel%
