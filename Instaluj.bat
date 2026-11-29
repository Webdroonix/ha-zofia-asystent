@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul || (echo Zainstaluj Pythona 3.10+ z python.org i zaznacz "Add python.exe to PATH". & start https://www.python.org/downloads/ & pause & exit /b)
echo Instaluje biblioteki...
python -m pip install --upgrade pip >nul
python -m pip install -r requirements.txt || (pause & exit /b)
python zofia.py --setup
pause
