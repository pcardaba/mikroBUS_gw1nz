@echo off
rem Run the mkbus_gw1nz FPGA tools from fpga\.venv (created by: python fpga\install.py).
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo mkbus_gw1nz is not installed yet: run  python "%~dp0install.py" 1>&2
    exit /b 1
)
"%~dp0.venv\Scripts\python.exe" -m mkbus_gw1nz %*
