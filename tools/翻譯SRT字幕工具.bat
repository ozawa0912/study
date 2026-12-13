@echo off
chcp 65001 >nul
setlocal
set "PY=%~dp0.venv\Scripts\python.exe"
set "SCRIPT=%~dp0translate_srt.py"
if "%~1"=="" goto noarg
"%PY%" "%SCRIPT%" --interactive %*
goto done
:noarg
"%PY%" "%SCRIPT%" --interactive
:done
pause
