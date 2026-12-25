# Folio Windows packaging

This folder holds the Phase 11 packaging scripts for Windows:

- `folio.spec`: PyInstaller spec (onedir, windowed). Adds `alembic.ini` and
  `app/db/migrations` as bundle data, so `app/resources.py` finds them under
  `sys._MEIPASS`.
- `build.ps1`: creates `.venv-build`, installs the pinned packages, runs the
  tests, builds the frozen app, and compiles the installer if Inno Setup 6 is
  installed.
- `folio.iss`: Inno Setup script. Installs Folio per user (no admin rights),
  adds a Start Menu shortcut, checks for Tesseract, and offers the download
  page when Tesseract is missing. It does **not** bundle Tesseract, Ghostscript
  or any paid component.

## Exact Windows steps

These steps have **not** been run on Windows yet. Treat the first run as a
test.

1. Install on the build PC:
   - Windows 10 or 11, 64-bit.
   - 64-bit Python 3.12 (with the `py` launcher).
   - Inno Setup 6 (`ISCC.exe`), if you want the installer.
   - Internet access for `pip install`.
2. Get the code and open a PowerShell window (or Command Prompt) in the
   project folder:

   ```powershell
   git clone https://github.com/highnine699-del/folio.git folio
   cd folio
   ```

3. Build Folio (venv, packages, tests, PyInstaller, installer):

   ```powershell
   powershell -ExecutionPolicy Bypass -File packaging\build.ps1
   ```

   Expected output:
   - `dist\Folio\Folio.exe` (frozen onedir app)
   - `packaging\output\Folio-Setup.exe` (when Inno Setup 6 is found)

   Options:
   - `-SkipTests` skips `pytest`.
   - `-SkipInstaller` skips the Inno Setup step.

4. Run the self-test from source with the build virtual environment:

   ```powershell
   .venv-build\Scripts\python.exe -m app.main selftest
   ```

   Every required check must print `PASS`. Items marked `OPTIONAL` do not fail
   the self-test. The command returns exit code 0 when all required checks
   pass. The frozen windowed app has no console on Windows; when `selftest`
   runs there, the report goes to `%LOCALAPPDATA%\Folio\Folio\logs\selftest.txt`
   instead.

5. Compile the installer by hand (optional, if `build.ps1` did not find ISCC):

   ```powershell
   & "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" packaging\folio.iss
   ```

6. Install and check on a clean Windows PC (or a fresh Windows user account):
   - Run `packaging\output\Folio-Setup.exe` as a normal user. No admin prompt
     should appear.
   - Folio installs to `%LOCALAPPDATA%\Programs\Folio`.
   - The Start Menu shows `Folio`.
   - Start Folio. The first-run wizard appears. If Tesseract is missing, the
     wizard shows the download steps.
   - Install Tesseract from https://github.com/UB-Mannheim/tesseract/wiki with
     the English language data, then start Folio again.
   - Add a PDF in Scan or Add Papers, open it, and check the text is read.
   - Run `%LOCALAPPDATA%\Programs\Folio\Folio.exe` and confirm the database and
     logs are created in `%LOCALAPPDATA%\Folio\Folio`.

## Tesseract lookup order

`app/tesseract.py` looks in this order:

1. the `tesseract_path` setting
2. `FOLIO_TESSERACT_CMD` (optional launcher override)
3. `tesseract` on PATH
4. `C:\Program Files\Tesseract-OCR\tesseract.exe`
5. `C:\Program Files (x86)\Tesseract-OCR\tesseract.exe`

If it is not found, the first-run wizard and the Scan screen show the download
steps. OCR also uses this lookup, so a path in the `tesseract_path` setting is
enough on a computer where Tesseract is in a custom folder.

## What has NOT been tested

The build machine is Linux. None of the Windows-only steps below have been
run. The unit tests only simulate them (mock paths, a fake `sys._MEIPASS`
bundle, offscreen Qt widgets).

- `packaging\build.ps1` has not run on Windows: venv creation, `pip install`
  from `requirements.lock`, `pytest`, and PyInstaller build are untested on
  Windows.
- `packaging\folio.spec` has not been built with PyInstaller on Windows. The
  frozen resource paths (`sys._MEIPASS` for `alembic.ini`, migrations and
  templates) are covered only by a simulated test, not by a real bundle.
- `packaging\folio.iss` has not been compiled with Inno Setup, and the
  installer has not been run. The per-user install, Start Menu shortcut,
  `TesseractFound` check and download prompt are untested.
- `Folio.exe` has not been started from the frozen bundle on Windows. PySide6
  plugins, OpenCV, PyMuPDF, SQLAlchemy and keyring imports inside the bundle
  are untested.
- The Windows keyring backend (Windows Credential Locker) has not been tested
  for the self-test or Gemini key storage.
- LibreOffice / Microsoft Word detection and the Gmail client config check
  in the self-test have not been run on Windows.
- `python -m app.main selftest` has not been run on Windows. Its Linux output
  is the only output seen so far.
- No code signing: an unsigned installer shows the Windows SmartScreen
  "unknown publisher" warning. A code-signing certificate costs money and is
  not part of this free build.
- Tesseract is not bundled. The installer only checks for it and offers the
  download page. Ghostscript and paid components are not bundled, so the
  optional `ocrmypdf` PDF/A path is not part of this installer.
- `install_windows.bat` (the git-based setup script) is also untested on a
  real Windows PC.
