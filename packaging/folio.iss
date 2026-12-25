; Folio Inno Setup script (per-user install, Start Menu shortcut).
; Compile with Inno Setup 6:
;   ISCC.exe packaging\folio.iss
; It expects the PyInstaller onedir output in dist\Folio (see packaging\README.md).
; This installer does NOT bundle Ghostscript or any paid component.
; Tesseract is bundled only when packaging\vendor\tesseract-setup.exe is present
; (see packaging\README.md). Otherwise the installer checks for Tesseract and
; offers the download page if it is missing.
; The version comes from app/__init__.py through build.ps1 (/DMyAppVersion=...).

#define MyAppName "Folio"
#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif
#ifndef MySignTool
  #define MySignTool ""
#endif
#define MyAppPublisher "Folio"
#define MyAppExeName "Folio.exe"
#define TesseractUrl "https://github.com/UB-Mannheim/tesseract/wiki"

[Setup]
AppId={{7E2B6C1A-3F4D-4B8E-9A51-2C6D8F0E1B33}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=output
OutputBaseFilename=Folio-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#MyAppExeName}
#if MySignTool != ""
SignTool={#MySignTool}
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
; PyInstaller onedir bundle. No Ghostscript and no paid components.
Source: "..\dist\Folio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Optional bundled Tesseract installer (silent install below).
Source: "vendor\tesseract-setup.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall skipifsourcedoesntexist

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Start Folio"; Flags: nowait postinstall skipifsilent

[Code]
function TesseractOnPath(): Boolean;
var
  ResultCode: Integer;
begin
  if not Exec(ExpandConstant('{cmd}'), '/C where tesseract >nul 2>&1', '', SW_HIDE,
      ewWaitUntilTerminated, ResultCode) then
  begin
    Result := False;
    exit;
  end;
  Result := ResultCode = 0;
end;

function TesseractFound(): Boolean;
begin
  Result := TesseractOnPath()
    or FileExists(ExpandConstant('{pf}\Tesseract-OCR\tesseract.exe'))
    or FileExists(ExpandConstant('{pf32}\Tesseract-OCR\tesseract.exe'));
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  BundledInstaller: String;
begin
  if CurStep = ssPostInstall then
  begin
    if not TesseractFound() then
    begin
      BundledInstaller := ExpandConstant('{tmp}\tesseract-setup.exe');
      if FileExists(BundledInstaller) then
      begin
        Exec(BundledInstaller, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '',
          SW_HIDE, ewWaitUntilTerminated, ResultCode);
      end
      else
      if MsgBox(
        'Folio needs Tesseract OCR to read scanned pages.' + #13#10 + #13#10 +
        'Tesseract was not found on this computer.' + #13#10 +
        'Download it from: {#TesseractUrl}' + #13#10 + #13#10 +
        'Install it with the English language data, then start Folio again.' + #13#10 + #13#10 +
        'Open the download page now?',
        mbConfirmation, MB_YESNO) = IDYES then
      begin
        ShellExec('open', '{#TesseractUrl}', '', '', SW_SHOWNORMAL, ewNoWait, ResultCode);
      end;
    end;
  end;
end;
