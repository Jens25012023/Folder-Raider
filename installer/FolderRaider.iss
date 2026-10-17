#ifndef AppVersion
  #define AppVersion "2.0.0"
#endif

[Setup]
AppId={{71806E28-11B4-4DAE-9549-3DD07858E342}
AppName=Folder Raider
AppVersion={#AppVersion}
AppPublisher=Folder Raider
DefaultDirName={autopf}\Folder Raider
DefaultGroupName=Folder Raider
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\FolderRaider.exe
CloseApplications=no
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "german"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktopicon"; Description: "Desktop-Verknuepfung erstellen"; Flags: unchecked

[Files]
Source: "..\dist\FolderRaider.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\FolderRaiderService\*"; DestDir: "{app}\Service"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "service.ps1"; DestDir: "{app}\Installer"; Flags: ignoreversion
Source: "service.ps1"; Flags: dontcopy

[Icons]
Name: "{group}\Folder Raider"; Filename: "{app}\FolderRaider.exe"
Name: "{group}\Windows-Dienste konfigurieren"; Filename: "{sys}\services.msc"
Name: "{group}\Folder Raider deinstallieren"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Folder Raider"; Filename: "{app}\FolderRaider.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\FolderRaider.exe"; Description: "Folder Raider starten und konfigurieren"; Flags: nowait postinstall skipifsilent runasoriginaluser

[Code]
function RunServiceAction(Action, Script: String): Boolean;
var
  ResultCode: Integer;
  Params: String;
begin
  Params := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + Script +
    '" -Action ' + Action + ' -InstallDir "' + ExpandConstant('{app}') + '"';
  Result := Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    Params, '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Log(Format('Service action %s: execution=%d, result=%d', [Action, Ord(Result), ResultCode]));
  if Result then
    Result := ResultCode = 0;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  ExtractTemporaryFile('service.ps1');
  if not RunServiceAction('Check', ExpandConstant('{tmp}\service.ps1')) then
    Result := 'Bitte Folder Raider ueber das Tray-Menue beenden und einen laufenden ' +
      'Folder-Raider-Dienst in services.msc stoppen. Ein bereits vorhandener Dienst muss ' +
      'zu diesem Installationsordner gehoeren. Danach erneut versuchen.'
  else
    Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    if not RunServiceAction('Install', ExpandConstant('{app}\Installer\service.ps1')) then
      RaiseException('Der Windows-Dienst konnte nicht registriert werden. ' +
        'Die Installation ist nicht vollstaendig. Setup erneut ausfuehren und das Setup-Protokoll pruefen.');
  end;
end;

function InitializeUninstall(): Boolean;
begin
  Result := RunServiceAction('Check', ExpandConstant('{app}\Installer\service.ps1'));
  if not Result then
  begin
    MsgBox('Bitte Folder Raider und den Dienst zuerst beenden. Die Deinstallation wurde abgebrochen.',
      mbError, MB_OK);
    Exit;
  end;
  Result := RunServiceAction('Uninstall', ExpandConstant('{app}\Installer\service.ps1'));
  if not Result then
    MsgBox('Der Dienst konnte nicht entfernt werden. Die Programmdateien bleiben erhalten.',
      mbError, MB_OK);
end;
