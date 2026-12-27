@echo off
rem Reinstala / repara la configuracion de OBS, GSI y el acceso directo del Escritorio.
rem Cerra OBS antes de ejecutar esto.
cd /d "%~dp0.."
python -m clipper install --force
python -m clipper doctor
pause
