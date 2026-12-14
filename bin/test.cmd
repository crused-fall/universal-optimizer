@echo off
setlocal
call "%~dp0workspace.cmd" || exit /b 1
if not exist "%UV_PROJECT_ENVIRONMENT%\Scripts\python.exe" (
  echo Workspace not ready. Run bin\setup.cmd first. 1>&2
  exit /b 1
)
"%UV_PROJECT_ENVIRONMENT%\Scripts\python.exe" -I -m pytest -q "%UO_ROOT%\tests" %*
exit /b %ERRORLEVEL%
