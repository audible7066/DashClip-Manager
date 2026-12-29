; Built by build.py, which prepares build\app and passes the version.
#define Name "DashClip Manager"

[Setup]
; Never change AppId: Windows recognizes earlier versions by it.
AppId={{6C1E5B0A-3F0D-4C38-9B5E-7E2D54C1A9F3}
AppName={#Name}
AppVersion={#Version}
AppVerName={#Name} {#Version}
AppPublisher=Jan Paweł Pierwszy
AppPublisherURL=https://github.com/audible7066/DashClip-Manager
AppSupportURL=https://github.com/audible7066/DashClip-Manager/issues
VersionInfoVersion={#Version}
; Only for the current user, so no administrator rights are needed.
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#Name}
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
AppMutex=DashClipManagerRunning
CloseApplications=no
WizardStyle=modern
ShowLanguageDialog=auto
SetupIconFile=dashclip.ico
UninstallDisplayIcon={app}\dashclip.ico
Compression=lzma2/max
SolidCompression=yes
OutputDir=..\build
OutputBaseFilename=DashClip-Manager-Setup-{#Version}

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "pl"; MessagesFile: "compiler:Languages\Polish.isl"

[CustomMessages]
en.DeleteData=Also delete the settings, the archive index, the saved clip keys and the remembered Tesla sign-in?%n%nYour recordings and the archive folder will not be touched.
pl.DeleteData=Usunąć też ustawienia, indeks archiwum, zapamiętane klucze nagrań i sesję logowania do Tesli?%n%nNagrania i folder archiwum pozostaną nietknięte.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
; No leftovers of the previous version.
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\program"

[Files]
Source: "..\build\app\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#Name}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m dashclip"; WorkingDir: "{app}"; IconFilename: "{app}\dashclip.ico"
Name: "{autodesktop}\{#Name}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m dashclip"; WorkingDir: "{app}"; IconFilename: "{app}\dashclip.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-m dashclip"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,{#Name}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Files that Python creates while running.
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\program"

[Code]
procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  Data: String;
begin
  Data := ExpandConstant('{localappdata}\{#Name}');
  if (Step = usPostUninstall) and not UninstallSilent and DirExists(Data) then
    if MsgBox(CustomMessage('DeleteData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(Data, True, True, True);
end;
