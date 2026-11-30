@echo off
setlocal
title Allbaro Server - GitHub Auto Update
pushd "%~dp0" || exit /b 1
where py.exe >nul 2>&1
if errorlevel 1 goto use_python
py -3 -X utf8 supervisor.py
goto done
:use_python
python -X utf8 supervisor.py
:done
set "ALLBARO_EXIT=%errorlevel%"
popd
pause
exit /b %ALLBARO_EXIT%
