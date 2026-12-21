@echo off
cd /d "%~dp0"
python -m PyInstaller --noconfirm --clean ProxyPrintGUI.spec
if errorlevel 1 exit /b 1

if not exist "..\..\Release\ProxyPrintGUI" mkdir "..\..\Release\ProxyPrintGUI"
copy /Y "dist\ProxyPrintGUI.exe" "..\..\Release\ProxyPrintGUI\ProxyPrintGUI.exe"