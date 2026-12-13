@echo off
rem Start the cadai worker on the Windows station that has MicroStation V8i.
rem Edit config\cadai.config.json first (seed DGN, ustation.exe, CadBridge.mvba).
setlocal
cd /d "%~dp0.."
python windows-worker\worker.py --queue "%~dp0queue" %*
endlocal
