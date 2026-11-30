@echo off
setlocal
title Allbaro Local AI Server
pushd "%~dp0" || goto bad_folder
if not exist "server.py" goto missing_files
if not exist "index.html" goto missing_files

where py.exe >nul 2>&1
if errorlevel 1 goto try_python
py -3 -c "import sys; sys.exit(sys.version_info < (3, 8))" >nul 2>&1
if errorlevel 1 goto try_python
call :starting
py -3 -X utf8 server.py --lan
goto finished

:try_python
where python.exe >nul 2>&1
if errorlevel 1 goto missing_python
python -c "import sys; sys.exit(sys.version_info < (3, 8))" >nul 2>&1
if errorlevel 1 goto missing_python
call :starting
python -X utf8 server.py --lan
goto finished

:starting
echo Starting Allbaro Local AI Web on port 8790...
echo Keep this window open. Keep KoboldCpp running on port 5001.
exit /b 0

:finished
set "ALLBARO_EXIT=%errorlevel%"
if not "%ALLBARO_EXIT%"=="0" echo Server exited with code %ALLBARO_EXIT%. Check the message above.
popd
pause
exit /b %ALLBARO_EXIT%

:missing_files
echo Extract the full ZIP and run this file next to server.py and index.html.
popd
pause
exit /b 1

:missing_python
echo Python 3.8 or newer was not found. Install Python 3 and reopen this file.
popd
pause
exit /b 1

:bad_folder
echo Could not open the application folder. Extract the ZIP into a local folder.
pause
exit /b 1
