<#
Build Folio on Windows.

Steps:
  1. Create a build virtual environment (.venv-build).
  2. Install the pinned packages from requirements.lock and Folio itself.
  3. Run the test suite.
  4. Build the frozen app with PyInstaller (dist\Folio\Folio.exe).
  5. Compile the Inno Setup installer if Inno Setup 6 (ISCC.exe) is found.
  6. Optional code signing when FOLIO_SIGN_PFX and signtool.exe are present.

The version comes from app\__init__.py (__version__) and is passed to the
installer. Put the official Tesseract installer at
packaging\vendor\tesseract-setup.exe to bundle it in the installer.

Usage (from the project root):
  powershell -ExecutionPolicy Bypass -File packaging\build.ps1
  powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -SkipTests
  powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -SkipInstaller
#>
param(
    [switch]$SkipTests,
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Root ".venv-build"
$VenvPython = Join-Path $Venv "Scripts\python.exe"

Set-Location $Root
Write-Host "Project folder: $Root"

# Version stamp: one source, app\__init__.py.
$InitFile = Join-Path $Root "app\__init__.py"
$VersionMatch = Select-String -Path $InitFile -Pattern '__version__\s*=\s*"([^"]+)"'
if (-not $VersionMatch) {
    throw "Could not read __version__ from $InitFile."
}
$Version = $VersionMatch.Matches[0].Groups[1].Value
Write-Host "Folio version: $Version"

if (-not (Test-Path $VenvPython)) {
    Write-Host "Creating the build virtual environment..."
    $PythonCmd = "python"
    $PythonArgs = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $PythonCmd = "py"
        $PythonArgs = @("-3.12")
    }
    & $PythonCmd @PythonArgs -m venv $Venv
    if ($LASTEXITCODE -ne 0) {
        throw "Could not create the virtual environment. Install 64-bit Python 3.12 and try again."
    }
}

Write-Host "Installing packages from requirements.lock..."
& $VenvPython -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed." }

& $VenvPython -m pip install -r (Join-Path $Root "requirements.lock")
if ($LASTEXITCODE -ne 0) { throw "Installing requirements.lock failed." }

& $VenvPython -m pip install --no-deps -e .
if ($LASTEXITCODE -ne 0) { throw "Installing Folio failed." }

if (-not $SkipTests) {
    Write-Host "Running the test suite..."
    & $VenvPython -m pytest
    if ($LASTEXITCODE -ne 0) { throw "The test suite failed. The build stops here." }
} else {
    Write-Host "Tests skipped (-SkipTests)."
}

Write-Host "Running the self-test..."
& $VenvPython -m app.main selftest
if ($LASTEXITCODE -ne 0) {
    Write-Host "The self-test reported a FAIL item. Fix it before you share the installer."
}

Write-Host "Building the frozen app with PyInstaller..."
& $VenvPython -m PyInstaller --noconfirm --clean (Join-Path $Root "packaging\folio.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

$Exe = Join-Path $Root "dist\Folio\Folio.exe"
if (-not (Test-Path $Exe)) {
    throw "PyInstaller finished but $Exe was not found."
}
Write-Host "Frozen app: $Exe"

function Invoke-FolioSign {
    param([string]$Target)
    if (-not $env:FOLIO_SIGN_PFX) { return }
    $Signtool = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if (-not $Signtool) {
        Write-Host "FOLIO_SIGN_PFX is set but signtool.exe was not found. Skipping signing."
        return
    }
    $Timestamp = $env:FOLIO_TIMESTAMP_URL
    if (-not $Timestamp) { $Timestamp = "http://timestamp.digicert.com" }
    Write-Host "Signing $Target..."
    $SignArgs = @("sign", "/fd", "sha256", "/f", $env:FOLIO_SIGN_PFX,
        "/tr", $Timestamp, "/td", "sha256")
    if ($env:FOLIO_SIGN_PFX_PASSWORD) {
        $SignArgs += @("/p", $env:FOLIO_SIGN_PFX_PASSWORD)
    }
    $SignArgs += $Target
    & $Signtool.Source @SignArgs
    if ($LASTEXITCODE -ne 0) { throw "Code signing failed for $Target." }
}

Invoke-FolioSign -Target $Exe

if (-not $SkipInstaller) {
    $Iscc = $null
    $ProgramFilesX86 = [Environment]::GetEnvironmentVariable("ProgramFiles(x86)")
    $Candidates = @()
    if ($ProgramFilesX86) {
        $Candidates += (Join-Path $ProgramFilesX86 "Inno Setup 6\ISCC.exe")
    }
    if ($env:ProgramFiles) {
        $Candidates += (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe")
    }
    foreach ($Candidate in $Candidates) {
        if ((Test-Path $Candidate) -and (-not $Iscc)) {
            $Iscc = $Candidate
        }
    }
    $BundledTesseract = Join-Path $Root "packaging\vendor\tesseract-setup.exe"
    if (Test-Path $BundledTesseract) {
        Write-Host "Tesseract installer found: it will be bundled in the installer."
    } else {
        Write-Host "No bundled Tesseract installer at packaging\vendor\tesseract-setup.exe."
        Write-Host "The installer will check for Tesseract and offer the download page."
    }
    if ($Iscc) {
        Write-Host "Compiling the installer with $Iscc..."
        $IsccArgs = @("/DMyAppVersion=$Version")
        if ($env:FOLIO_SIGN_TOOL) {
            $IsccArgs += "/DMySignTool=$($env:FOLIO_SIGN_TOOL)"
        }
        $IsccArgs += (Join-Path $Root "packaging\folio.iss")
        & $Iscc @IsccArgs
        if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed." }
        $Setup = Join-Path $Root "packaging\output\Folio-Setup.exe"
        if (Test-Path $Setup) {
            Write-Host "Installer: $Setup"
            Invoke-FolioSign -Target $Setup
        } else {
            Write-Host "Inno Setup finished but $Setup was not found."
        }
    } else {
        Write-Host "Inno Setup 6 (ISCC.exe) was not found. Install Inno Setup 6, then run:"
        Write-Host "  ISCC.exe /DMyAppVersion=$Version packaging\folio.iss"
    }
} else {
    Write-Host "Installer compile skipped (-SkipInstaller)."
}

Write-Host "Build finished for Folio $Version."
