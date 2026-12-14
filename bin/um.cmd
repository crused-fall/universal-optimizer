@echo off
setlocal
call "%~dp0workspace.cmd" || exit /b 1
rem um win uses LOCALAPPDATA independently of UM_HOME.
set "LOCALAPPDATA=%UO_LOCAL%\appdata"
set "APPDATA=%UO_LOCAL%\roaming"
set "USERPROFILE=%UO_LOCAL%\home"
set "HOME=%USERPROFILE%"
if not exist "%UV_PROJECT_ENVIRONMENT%\Scripts\python.exe" (
  echo Workspace not ready. Run bin\setup.cmd first. 1>&2
  exit /b 1
)
"%UV_PROJECT_ENVIRONMENT%\Scripts\python.exe" -I -m um %*
exit /b %ERRORLEVEL%
