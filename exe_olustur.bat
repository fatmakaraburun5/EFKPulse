@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title EFKPulse EXE Build

set "VENV=%~dp0.venv"
set "PYEXE=%VENV%\Scripts\python.exe"

if not exist "%PYEXE%" (
    echo [EFKPulse] Derleme ortami hazirlaniyor...
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3 -m venv "%VENV%"
    ) else (
        python -m venv "%VENV%"
    )
    if not exist "%PYEXE%" (
        echo [EFKPulse] Python 3 bulunamadi. Derleme icin Python 3.10+ gerekir.
        pause
        exit /b 1
    )
)

"%PYEXE%" -c "import PyInstaller, webview, psutil, PIL, uiautomation" >nul 2>nul
if errorlevel 1 (
    echo [EFKPulse] Derleme paketleri yukleniyor: pyinstaller, pywebview, psutil, Pillow, uiautomation...
    "%PYEXE%" -m pip install -r "%~dp0packaging\requirements-build.txt" --disable-pip-version-check -q
    if errorlevel 1 (
        echo [EFKPulse] Paket kurulumu tamamlanamadi. Internet baglantinizi kontrol edin.
        pause
        exit /b 1
    )
)

echo [EFKPulse] Tek dosya EXE derleniyor: dist\EFKPulse.exe ...
"%PYEXE%" -m PyInstaller --noconfirm --clean "%~dp0EFKPulse.spec"
if errorlevel 1 (
    echo [EFKPulse] Derleme basarisiz oldu.
    pause
    exit /b 1
)

if exist "%~dp0dist\EFKPulse.exe" (
    echo.
    echo [EFKPulse] Hazir: "%~dp0dist\EFKPulse.exe"
    echo Bu dosyayi Python kurulu olmayan Windows 10/11 bilgisayarlara kopyalayip cift tiklayarak calistirabilirsiniz.
) else (
    echo [EFKPulse] dist\EFKPulse.exe olusturulamadi.
    pause
    exit /b 1
)
if /I not "%~1"=="--sessiz" pause
exit /b 0
