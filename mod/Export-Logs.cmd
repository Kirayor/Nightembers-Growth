@echo off
setlocal
cd /d "%~dp0runtime"
python\python.exe -c "from pathlib import Path;from night_runtime.test_retention import export_diagnostics;print(export_diagnostics(Path.cwd()))"
pause
