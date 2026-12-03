@echo off
setlocal

cd /d "%~dp0"

echo ============================================================
echo   Model Bench - One-Click Build
echo ============================================================
echo.

REM ---------- 1. Locate Python ----------
set "PY="
if exist "C:\Users\17297\AppData\Local\Programs\Python\Python314\python.exe" set "PY=C:\Users\17297\AppData\Local\Programs\Python\Python314\python.exe"
if not defined PY for /f "delims=" %%i in ('where python 2^>nul') do if not defined PY set "PY=%%i"

if not defined PY goto nopython

echo [1/5] Python: %PY%
"%PY%" --version
echo.

REM ---------- 2. Dependencies ----------
echo [2/5] Checking dependencies...
"%PY%" -c "import PyInstaller" 2>nul
if errorlevel 1 goto install_pyinstaller
"%PY%" -c "import h2" 2>nul
if errorlevel 1 goto install_h2
echo       Dependencies OK
echo.
goto syntax

:install_pyinstaller
echo       PyInstaller missing, installing...
"%PY%" -m pip install pyinstaller --quiet
if errorlevel 1 goto fail_pyinstaller
"%PY%" -c "import h2" 2>nul
if errorlevel 1 goto install_h2
echo       Dependencies OK
echo.
goto syntax

:install_h2
echo       h2 missing, installing (needed for proxy support)...
"%PY%" -m pip install h2 hpack --quiet
echo       Dependencies OK
echo.

:syntax
REM ---------- 3. Syntax check ----------
echo [3/5] Checking source syntax...
"%PY%" -c "import ast,io; src=io.open('model_bench.py',encoding='utf-8').read(); ast.parse(src); print('       Syntax OK')"
if errorlevel 1 goto fail_syntax
echo.

REM ---------- 4. Clean and package ----------
echo [4/5] Cleaning and packaging...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist __pycache__ rmdir /s /q __pycache__

"%PY%" -m PyInstaller --clean --noconfirm build.spec
if errorlevel 1 goto fail_build
echo.

REM ---------- 5. Deploy to Desktop ----------
echo [5/5] Deploying to source folder...
REM Deployment is done by deploy.py (handles the Chinese file name)
REM because of the OEM code page, Python handles it correctly.
"%PY%" deploy.py
if errorlevel 1 goto fail_deploy
echo.

echo ============================================================
echo   Build complete. EXE is in this folder.
echo ============================================================
echo.
pause
exit /b 0

:nopython
echo [ERROR] Python not found.
echo Install Python 3.8+ and enable "Add to PATH", or run:
echo     pip install pyinstaller
pause
exit /b 1

:fail_pyinstaller
echo [ERROR] Failed to install Pyinstaller. Run: pip install pyinstaller
pause
exit /b 1

:fail_syntax
echo [ERROR] Syntax error in model_bench.py. Build aborted.
pause
exit /b 1

:fail_build
echo [ERROR] Packaging failed.
pause
exit /b 1

:fail_deploy
echo [ERROR] Deploy to source folder failed.
pause
exit /b 1
