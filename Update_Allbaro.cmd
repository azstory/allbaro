@echo off
setlocal
pushd "%~dp0" || goto failed
git pull --ff-only
if errorlevel 1 goto failed_in_folder
call "%~dp0Start_Allbaro_Local.cmd"
set "ALLBARO_EXIT=%errorlevel%"
popd
exit /b %ALLBARO_EXIT%

:failed_in_folder
popd
:failed
echo Update failed. Check Git and the error above.
pause
exit /b 1
