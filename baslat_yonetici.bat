@echo off
rem EFKPulse'u yonetici yetkisiyle baslatmak icin UAC istemi acar.
cd /d "%~dp0"
powershell -NoLogo -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~dp0baslat.bat' -Verb RunAs"
exit /b 0
