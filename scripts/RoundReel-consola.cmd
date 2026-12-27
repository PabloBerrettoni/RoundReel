@echo off
rem Abre RoundReel mostrando la consola (util para ver errores / depurar).
cd /d "%~dp0.."
python -m clipper app
pause
