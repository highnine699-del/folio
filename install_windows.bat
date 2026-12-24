@echo off
setlocal EnableExtensions DisableDelayedExpansion
title Folio installer for Windows

rem Folio Windows installer.
rem Installs Git, Python 3.12 and Tesseract OCR with winget, clones Folio from
rem git, creates a virtual environment and installs the pinned packages.
rem Optional: set FOLIO_INSTALL_DIR or FOLIO_REPO_URL before running.

if not defined FOLIO_REPO_URL set "FOLIO_REPO_URL=https://github.com/highnine699-del/folio.git"
if not defined FOLIO_INSTALL_DIR set "FOLIO_INSTALL_DIR=%LOCALAPPDATA%\Folio"
set "REPO_DIR=%FOLIO_INSTALL_DIR%\app"
set "LAUNCHER=%FOLIO_INSTALL_DIR%\run_folio.bat"
set "VENV_PY=%REPO_DIR%\.venv\Scripts\python.exe"
set "VENV_PYW=%REPO_DIR%\.venv\Scripts\pythonw.exe"
set "PF86=%ProgramFiles(x86)%"
set "PS_EXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%PS_EXE%" set "PS_EXE=powershell.exe"

echo.
echo ============================================================
echo  Folio installer
echo ============================================================
echo  Folio will be installed in:
echo    "%REPO_DIR%"
echo  Your documents and database stay in the Folio data folder.
echo ============================================================
echo.

rem Find winget. It ships with App Installer on Windows 10 and 11.
set "WINGET_EXE="
for /f "delims=" %%I in ('where winget 2^>nul') do if not defined WINGET_EXE set "WINGET_EXE=%%I"
if not defined WINGET_EXE if exist "%LocalAppData%\Microsoft\WindowsApps\winget.exe" set "WINGET_EXE=%LocalAppData%\Microsoft\WindowsApps\winget.exe"
if not defined WINGET_EXE goto :no_winget

rem ---- Git ---------------------------------------------------------------
call :find_git
if not defined GIT_EXE (
    call :install_pkg Git.Git
    call :find_git
)
if not defined GIT_EXE goto :no_git
echo Git: "%GIT_EXE%"

rem ---- Python 3.11 or newer ----------------------------------------------
call :find_python
if not defined PY_EXE (
    call :install_pkg Python.Python.3.12
    call :find_python
)
if not defined PY_EXE goto :no_python
echo Python: "%PY_EXE%"

rem ---- Tesseract OCR -----------------------------------------------------
call :find_tesseract
if not defined TESS_EXE (
    call :install_pkg UB-Mannheim.TesseractOCR
    call :find_tesseract
)
if not defined TESS_EXE goto :no_tesseract
echo Tesseract: "%TESS_EXE%"

rem ---- Get the source code from git --------------------------------------
if exist "%REPO_DIR%\.git" (
    echo.
    echo Updating Folio source code...
    "%GIT_EXE%" -C "%REPO_DIR%" pull --ff-only
    if errorlevel 1 goto :git_update_failed
) else (
    if exist "%REPO_DIR%" (
        echo.
        echo The folder "%REPO_DIR%" exists but is not a git clone.
        echo Rename or remove that folder, then run this script again.
        goto :fail
    )
    echo.
    echo Downloading Folio from git...
    "%GIT_EXE%" clone "%FOLIO_REPO_URL%" "%REPO_DIR%"
    if errorlevel 1 goto :git_clone_failed
)

if not exist "%REPO_DIR%\requirements.lock" goto :bad_clone

rem ---- Virtual environment and Python packages ---------------------------
echo.
echo Creating the Python environment...
if not exist "%VENV_PY%" (
    "%PY_EXE%" -m venv "%REPO_DIR%\.venv"
    if errorlevel 1 goto :venv_failed
)
if not exist "%VENV_PY%" goto :venv_failed
if not exist "%VENV_PYW%" goto :venv_failed

echo.
echo Installing the pinned Python packages. This can take a few minutes...
pushd "%REPO_DIR%"
if errorlevel 1 goto :pip_failed
"%VENV_PY%" -m pip install --disable-pip-version-check --upgrade pip
if errorlevel 1 (
    popd
    goto :pip_failed
)
"%VENV_PY%" -m pip install --disable-pip-version-check -r requirements.lock
if errorlevel 1 (
    popd
    goto :pip_failed
)
"%VENV_PY%" -m pip install --disable-pip-version-check -e . --no-deps
if errorlevel 1 (
    popd
    goto :pip_failed
)
popd

"%VENV_PY%" -c "import app, PySide6, pytesseract" >nul 2>&1
if errorlevel 1 (
    echo.
    echo Installing the Microsoft Visual C++ Redistributable...
    call :install_pkg Microsoft.VCRedist.2015+.x64
    "%VENV_PY%" -c "import app, PySide6, pytesseract" >nul 2>&1
    if errorlevel 1 goto :import_failed
)

rem ---- Launcher bat and shortcuts ----------------------------------------
echo.
echo Creating the Folio launcher and shortcut...
if not exist "%FOLIO_INSTALL_DIR%" mkdir "%FOLIO_INSTALL_DIR%"
del /q "%LAUNCHER%" >nul 2>&1
> "%LAUNCHER%" echo @echo off
>> "%LAUNCHER%" echo setlocal
>> "%LAUNCHER%" echo set "FOLIO_TESSERACT_CMD=%TESS_EXE%"
>> "%LAUNCHER%" echo set "PYTHONUTF8=1"
>> "%LAUNCHER%" echo cd /d "%REPO_DIR%"
>> "%LAUNCHER%" echo start "" "%REPO_DIR%\.venv\Scripts\pythonw.exe" -m app.main
if not exist "%LAUNCHER%" goto :shortcut_failed

set "FOLIO_LAUNCHER=%LAUNCHER%"
set "FOLIO_REPO_DIR=%REPO_DIR%"
"%PS_EXE%" -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $icon = (Join-Path $env:SystemRoot 'System32\shell32.dll') + ',220'; $places = @((Join-Path ([Environment]::GetFolderPath('Desktop')) 'Folio.lnk'), (Join-Path ([Environment]::GetFolderPath('Programs')) 'Folio.lnk')); foreach ($path in $places) { $s = $ws.CreateShortcut($path); $s.TargetPath = $env:FOLIO_LAUNCHER; $s.WorkingDirectory = $env:FOLIO_REPO_DIR; $s.IconLocation = $icon; $s.Description = 'Folio'; $s.Save() }"
if errorlevel 1 echo Warning: the Folio shortcut could not be created. Use run_folio.bat instead.

echo.
echo ============================================================
echo  Folio is ready.
echo.
echo  Open Folio with the Desktop shortcut, the Start menu
echo  shortcut, or this file:
echo    "%LAUNCHER%"
echo.
echo  On first run, Folio shows the setup wizard.
echo  Data folder: %%LOCALAPPDATA%%\Folio\Folio (or FOLIO_DATA_DIR if set)
echo.
echo  Optional: Microsoft Word or LibreOffice for PDF letters.
echo  Optional: Gemini or Ollama can be set in Settings later.
echo  No AI provider is required.
echo ============================================================
echo.

choice /C YN /N /M "Start Folio now? Press Y for yes or N for no: "
if errorlevel 2 goto :finished
start "" "%LAUNCHER%"

:finished
echo.
echo Done. Press any key to close this window.
pause >nul
exit /b 0

rem ---- helper: install a winget package ----------------------------------
:install_pkg
echo.
echo Installing %~1 with winget...
echo If Windows asks for permission, choose Yes.
"%WINGET_EXE%" install --id "%~1" -e --source winget --accept-package-agreements --accept-source-agreements
exit /b 0

rem ---- helper: locate git.exe --------------------------------------------
:find_git
set "GIT_EXE="
for /f "delims=" %%I in ('where git 2^>nul') do if not defined GIT_EXE set "GIT_EXE=%%I"
if not defined GIT_EXE if exist "%ProgramFiles%\Git\cmd\git.exe" set "GIT_EXE=%ProgramFiles%\Git\cmd\git.exe"
if not defined GIT_EXE if exist "%PF86%\Git\cmd\git.exe" set "GIT_EXE=%PF86%\Git\cmd\git.exe"
if not defined GIT_EXE if exist "%LocalAppData%\Programs\Git\cmd\git.exe" set "GIT_EXE=%LocalAppData%\Programs\Git\cmd\git.exe"
if not defined GIT_EXE exit /b 0
"%GIT_EXE%" --version >nul 2>&1
if errorlevel 1 set "GIT_EXE="
exit /b 0

rem ---- helper: locate python.exe 3.11 or newer ---------------------------
:find_python
set "PY_EXE="
call :try_python "%LocalAppData%\Programs\Python\Python312\python.exe"
call :try_python "%LocalAppData%\Programs\Python\Python311\python.exe"
call :try_python "%LocalAppData%\Programs\Python\Python313\python.exe"
call :try_python "%ProgramFiles%\Python312\python.exe"
call :try_python "%ProgramFiles%\Python311\python.exe"
call :try_python "%ProgramFiles%\Python313\python.exe"
if defined PY_EXE exit /b 0
where py >nul 2>&1
if errorlevel 1 goto :where_python
for /f "delims=" %%I in ('py -3.12 -c "import sys;print(sys.executable)" 2^>nul') do call :try_python "%%I"
if defined PY_EXE exit /b 0
for /f "delims=" %%I in ('py -3.11 -c "import sys;print(sys.executable)" 2^>nul') do call :try_python "%%I"
if defined PY_EXE exit /b 0
for /f "delims=" %%I in ('py -3.13 -c "import sys;print(sys.executable)" 2^>nul') do call :try_python "%%I"
if defined PY_EXE exit /b 0
:where_python
for /f "delims=" %%I in ('where python 2^>nul') do call :try_python "%%I"
exit /b 0

:try_python
if defined PY_EXE exit /b 0
if not exist "%~1" exit /b 0
rem Skip the Microsoft Store stub in WindowsApps. It can open the Store.
set "PY_CAND=%~1"
if /i not "%PY_CAND:\WindowsApps\=%"=="%PY_CAND%" exit /b 0
"%~1" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 set "PY_EXE=%~1"
exit /b 0

rem ---- helper: locate tesseract.exe --------------------------------------
:find_tesseract
set "TESS_EXE="
for /f "delims=" %%I in ('where tesseract 2^>nul') do if not defined TESS_EXE set "TESS_EXE=%%I"
if not defined TESS_EXE if exist "%ProgramFiles%\Tesseract-OCR\tesseract.exe" set "TESS_EXE=%ProgramFiles%\Tesseract-OCR\tesseract.exe"
if not defined TESS_EXE if exist "%PF86%\Tesseract-OCR\tesseract.exe" set "TESS_EXE=%PF86%\Tesseract-OCR\tesseract.exe"
if not defined TESS_EXE if exist "%LocalAppData%\Programs\Tesseract-OCR\tesseract.exe" set "TESS_EXE=%LocalAppData%\Programs\Tesseract-OCR\tesseract.exe"
if not defined TESS_EXE exit /b 0
"%TESS_EXE%" --version >nul 2>&1
if errorlevel 1 set "TESS_EXE="
exit /b 0

rem ---- error messages ----------------------------------------------------
:no_winget
echo.
echo This script needs winget to install Git, Python and Tesseract.
echo Windows App Installer provides winget. It is free in the Microsoft Store.
echo Install "App Installer" from the Store, or install Git, Python 3.11+
echo and Tesseract OCR by hand, then run this script again.
start "" "ms-windows-store://pdp/?ProductId=9NBLGGH4NNS1"
goto :fail

:no_git
echo.
echo Git was not found after the install step.
echo Install Git from https://git-scm.com/download/win and run this script again.
goto :fail

:no_python
echo.
echo Python 3.11 or newer was not found after the install step.
echo Install Python from https://www.python.org/downloads/windows/ and run this script again.
goto :fail

:no_tesseract
echo.
echo Tesseract OCR was not found after the install step.
echo Install Tesseract from https://github.com/UB-Mannheim/tesseract/wiki and run this script again.
goto :fail

:git_update_failed
echo.
echo Could not update the Folio source code in:
echo   "%REPO_DIR%"
echo Check your internet connection. Close Folio if it is open and run this script again.
echo If the update still fails, rename or remove that folder and run the script again.
goto :fail

:git_clone_failed
echo.
echo Could not download Folio from git.
echo Check your internet connection and try again.
echo Git address: "%FOLIO_REPO_URL%"
goto :fail

:bad_clone
echo.
echo The Folio source folder is missing requirements.lock.
echo Remove the folder "%REPO_DIR%" and run this script again.
goto :fail

:venv_failed
echo.
echo Could not create the Python environment.
echo Check the drive has free space, remove "%REPO_DIR%\.venv" if it is partly made,
echo and run this script again.
goto :fail

:pip_failed
echo.
echo Installing the Python packages failed.
echo Check your internet connection. Close Folio if it is open.
echo If Python was just installed, close this window and run the script again.
goto :fail

:import_failed
echo.
echo Folio was installed but could not start a test import.
echo Install Microsoft Visual C++ Redistributable (x64) from:
echo https://aka.ms/vs/17/release/vc_redist.x64.exe
echo Then run this script again.
goto :fail

:shortcut_failed
echo.
echo Could not create the Folio launcher file.
echo Check free space and permissions for "%FOLIO_INSTALL_DIR%".
goto :fail

:fail
echo.
echo Folio setup did not finish.
echo.
pause
exit /b 1
