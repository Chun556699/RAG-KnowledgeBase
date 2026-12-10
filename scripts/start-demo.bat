@echo off
setlocal EnableExtensions
set ROOT=%~dp0..

echo [MACC] preparing backend...
cd /d "%ROOT%\backend"
set NEED_INSTALL=0
if not exist .venv (
  python -m venv .venv || exit /b 1
  set NEED_INSTALL=1
)
call .venv\Scripts\activate.bat
if "%NEED_INSTALL%"=="1" python -m pip install --upgrade pip || exit /b 1
python -m pip install -r requirements.txt || exit /b 1
if not exist .env copy .env.example .env >nul

start "MACC Backend" cmd /k "cd /d %ROOT%\backend && call .venv\Scripts\activate.bat && uvicorn app.main:app --host 0.0.0.0 --port 8000"

echo [MACC] preparing UniApp/Vue frontend...
cd /d "%ROOT%\frontend-uniapp"
if not exist node_modules (
  npm ci
)
start "MACC UniApp" cmd /k "cd /d %ROOT%\frontend-uniapp && npm run dev:h5 -- --host 0.0.0.0 --port 5173"

echo.
echo [MACC] Demo starting:
echo   Frontend: http://localhost:5173/#/
echo   Backend API docs: http://localhost:8000/docs
echo.
echo Optional real vector backends on Linux/macOS/Docker:
echo   cd backend ^&^& .venv\Scripts\activate.bat ^&^& pip install -r requirements-vector.txt
echo.
pause
