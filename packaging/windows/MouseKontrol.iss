; Inno Setup recipe for MouseKontrol-Setup.exe, run after PyInstaller:
;   ISCC /DAppVersion=0.1.0 packaging\windows\MouseKontrol.iss
; Installs for the current user only, so no administrator password is needed.

#ifndef AppVersion
  #error Pass the version: /DAppVersion=x.y.z
#endif

[Setup]
AppId={{7D0B3A57-52C5-4B0B-9A53-0C5D7F6E2B14}
AppName=MouseKontrol
AppVersion={#AppVersion}
AppPublisher=salihogz
AppPublisherURL=https://github.com/salihogz/MouseKontrol
DefaultDirName={autopf}\MouseKontrol
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
SourceDir=..\..
LicenseFile=LICENSE
OutputDir=dist
OutputBaseFilename=MouseKontrol-Setup
UninstallDisplayIcon={app}\MouseKontrol.exe
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
CloseApplications=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "tr"; MessagesFile: "compiler:Languages\Turkish.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
; Files of an older version must not mix with the new ones.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\MouseKontrol\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\MouseKontrol"; Filename: "{app}\MouseKontrol.exe"
Name: "{autodesktop}\MouseKontrol"; Filename: "{app}\MouseKontrol.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\MouseKontrol.exe"; Description: "{cm:LaunchProgram,MouseKontrol}"; Flags: nowait postinstall skipifsilent
