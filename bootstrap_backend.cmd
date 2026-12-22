@echo off
rem Portable backend bootstrap: all paths are relative to this script's directory.
setlocal EnableExtensions
set "ROOT=%~dp0"

if not exist "%ROOT%backend\run.py" (
  echo [ERROR] backend\run.py not found next to this script: "%ROOT%backend\run.py"
  endlocal & exit /b 1
)

rem 1) Create project-local virtual environment on first run (nothing machine-specific is required).
if not exist "%ROOT%.venv\Scripts\python.exe" (
  echo [首次运行] 未检测到 .venv，正在当前项目目录创建 Python 虚拟环境...
  rem Optional explicit interpreter: set PYTHON to a full python.exe path before running this script.
  if defined PYTHON if exist "%PYTHON%" (
    "%PYTHON%" -m venv "%ROOT%.venv" >nul 2>nul
  )
  if not exist "%ROOT%.venv\Scripts\python.exe" (
    where py >nul 2>nul
    if not errorlevel 1 py -3 -m venv "%ROOT%.venv" >nul 2>nul
  )
  if not exist "%ROOT%.venv\Scripts\python.exe" (
    where python >nul 2>nul
    if not errorlevel 1 python -m venv "%ROOT%.venv" >nul 2>nul
  )
  rem Common user-level Python installs (not necessarily on PATH).
  if not exist "%ROOT%.venv\Scripts\python.exe" (
    if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" -m venv "%ROOT%.venv" >nul 2>nul
  )
  if not exist "%ROOT%.venv\Scripts\python.exe" (
    for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
      if not exist "%ROOT%.venv\Scripts\python.exe" if exist "%%~D\python.exe" "%%~D\python.exe" -m venv "%ROOT%.venv" >nul 2>nul
    )
  )
  rem This project may run under DSH's bundled Python runtime if no system Python is installed.
  if not exist "%ROOT%.venv\Scripts\python.exe" (
    if exist "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" -m venv "%ROOT%.venv" >nul 2>nul
  )
  if not exist "%ROOT%.venv\Scripts\python.exe" (
    echo [ERROR] 无法创建虚拟环境。请先安装 Python 3.10+（安装时建议勾选 Add Python to PATH），
    echo         或设置环境变量 PYTHON 指向 python.exe 的完整路径后重新运行本脚本。
    echo         示例: set PYTHON=C:\Python312\python.exe
    endlocal & exit /b 1
  )
)

set "VPY=%ROOT%.venv\Scripts\python.exe"

rem 2) Check required backend packages; install from requirements.txt if missing.
"%VPY%" -c "import fastapi, uvicorn, pydantic, pydantic_settings, multipart, httpx, pypdf, docx, numpy" >nul 2>nul
if errorlevel 1 (
  echo [首次运行] 正在安装后端依赖（需要联网，仅首次）...
  "%VPY%" -m pip install --disable-pip-version-check --timeout 120 --retries 5 -r "%ROOT%backend\requirements.txt"
  if errorlevel 1 (
    echo [ERROR] 后端依赖安装失败，请检查网络或代理后重试。也可手动执行:
    echo         "%VPY%" -m pip install -r "%ROOT%backend\requirements.txt"
    endlocal & exit /b 1
  )
)

rem 3) First run: create local backend/.env from template without overwriting an existing one.
if not exist "%ROOT%backend\.env" (
  if exist "%ROOT%backend\.env.example" (
    copy /Y "%ROOT%backend\.env.example" "%ROOT%backend\.env" >nul
    echo [提示] 已生成 backend\.env（默认模拟模式）。如需真实 AI，请填写 LLM_API_KEY，把 LLM_MOCK 改为 false 后重启后端。
  )
)

endlocal & exit /b 0
