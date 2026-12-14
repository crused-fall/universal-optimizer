@echo off
setlocal
call "%~dp0workspace.cmd" || exit /b 1
if not exist "%UV_PROJECT_ENVIRONMENT%\Scripts\pythonw.exe" (
  echo Workspace not ready. Run bin\setup.cmd first. 1>&2
  pause
  exit /b 1
)
start "" /d "%UO_ROOT%" "%UV_PROJECT_ENVIRONMENT%\Scripts\pythonw.exe" -I -m uo monitor
