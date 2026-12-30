; Per-user Windows setup. build_portable.py passes Version, App and the file name.
; /PORTABLE=1 only unpacks the app. In-place updates use it.

[Setup]
AppId=usdb-downloader
AppName=USDB Downloader
AppVersion={#Version}
AppPublisher=Ngoc Quoc Huynh
AppPublisherURL=https://github.com/ngoc-quoc-huynh/usdb_downloader
UninstallDisplayName=USDB Downloader
; In-place updates need a folder that the user can write to.
PrivilegesRequired=lowest
DefaultDirName={autopf}\USDB Downloader
DisableDirPage=yes
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
MinVersion=10.0
ChangesEnvironment=not IsPortable
Uninstallable=not IsPortable
SolidCompression=yes
WizardStyle=modern

[Messages]
FinishedLabelNoIcons=Setup has installed [name].%n%nOpen a new PowerShell window and type:%n%nusdb-downloader --help

; Replace the EXE last, so the installed version still works if setup is cancelled.
[Files]
Source: "{#App}\runtime-v{#Version}\*"; DestDir: "{app}\runtime-v{#Version}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#App}\usdb-downloader.exe"; DestDir: "{app}"; Flags: ignoreversion

; Setup does not know about files from in-place updates. Match them by name, so
; songs saved in this folder stay.
[UninstallDelete]
Type: filesandordirs; Name: "{app}\.usdb-stage-*"
Type: filesandordirs; Name: "{app}\runtime-v*"
Type: files; Name: "{app}\usdb-downloader*.exe"
Type: dirifempty; Name: "{app}"

[Code]
function IsPortable: Boolean;
begin
  Result := ExpandConstant('{param:PORTABLE|0}') = '1';
end;

procedure UpdatePath(Installing: Boolean);
var
  Path, Entry: String;
  Position: Integer;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', Path) then
  begin
    // Never replace a PATH that exists but could not be read.
    if RegValueExists(HKCU, 'Environment', 'Path') then
      RaiseException('Could not read your PATH.');
    Path := '';
  end;

  Entry := ';' + ExpandConstant('{app}');
  Position := Pos(Lowercase(Entry + ';'), Lowercase(';' + Path + ';'));
  if Installing = (Position > 0) then
    exit;

  if Installing then
    Path := Path + Entry
  else
  begin
    Path := ';' + Path;
    Delete(Path, Position, Length(Entry));
  end;
  // Drop the separator before the first entry.
  if Copy(Path, 1, 1) = ';' then
    Delete(Path, 1, 1);

  if not RegWriteExpandStringValue(HKCU, 'Environment', 'Path', Path) then
    RaiseException('Could not update your PATH.');
end;

procedure RemoveOtherVersions;
var
  Folder: String;
  Found: TFindRec;
begin
  Folder := ExpandConstant('{app}\');
  if FindFirst(Folder + 'runtime-v*', Found) then
  try
    repeat
      if CompareText(Found.Name, 'runtime-v{#Version}') <> 0 then
        DelTree(Folder + Found.Name, True, True, True);
    until not FindNext(Found);
  finally
    FindClose(Found);
  end;
  DelTree(Folder + 'usdb-downloader-v*.exe', False, True, False);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and not IsPortable then
  begin
    RemoveOtherVersions;
    UpdatePath(True);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    UpdatePath(False);
end;
