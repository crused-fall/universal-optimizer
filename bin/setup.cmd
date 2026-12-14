@echo off
setlocal
call "%~dp0workspace.cmd" || exit /b 1
cd /d "%UO_ROOT%" || exit /b 1
if not exist "runs\" mkdir "runs" || exit /b 1
if not exist ".local\tools\" mkdir ".local\tools" || exit /b 1
pwsh.exe -NoProfile -NonInteractive -File "%~dp0get-uv.ps1" || exit /b 1
"%UO_LOCAL%\uv.exe" python install --no-registry --no-bin 3.12.16 || exit /b 1
"%UO_LOCAL%\uv.exe" sync --locked --python 3.12.16 --no-python-downloads
exit /b %ERRORLEVEL%
