@echo off
:: Overseer — single-command launcher (Windows cmd / double-click)
:: Usage: run.bat [--port 7788] [--live]
::
:: Runs the PowerShell launcher. If execution policy blocks it, run once:
::   powershell -Command "Set-ExecutionPolicy -Scope CurrentUser RemoteSigned"

pushd "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1" %*
popd
