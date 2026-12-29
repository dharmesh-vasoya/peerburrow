; The Windows installer. Built by pack/build.py, which gives Version.
[Setup]
AppId={{4897284E-F71A-4B03-9715-779A2DA64B51}
AppName=PeerBurrow
AppVersion={#Version}
AppPublisher=PeerBurrow
AppPublisherURL=https://github.com/dharmesh-vasoya/peerburrow
VersionInfoVersion={#Version}
DefaultDirName={autopf}\PeerBurrow
DisableProgramGroupPage=yes
DisableDirPage=auto
; For this user only: no administrator needed
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
LicenseFile=..\LICENSE
SetupIconFile=..\build\peerburrow.ico
UninstallDisplayIcon={app}\PeerBurrow.exe
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
; An older version that is open is closed, or its files could not be replaced
CloseApplications=force
RestartApplications=no
OutputDir=..\dist
OutputBaseFilename=PeerBurrow-Setup

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\PeerBurrow\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"

[Icons]
Name: "{autoprograms}\PeerBurrow"; Filename: "{app}\PeerBurrow.exe"
Name: "{autodesktop}\PeerBurrow"; Filename: "{app}\PeerBurrow.exe"; Tasks: desktopicon

[Registry]
; "Start with Windows" is chosen in the app. Only taken away here, when the app is.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "PeerBurrow"; ValueType: none; Flags: dontcreatekey uninsdeletevalue
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"; ValueName: "PeerBurrow"; ValueType: none; Flags: dontcreatekey uninsdeletevalue

[Run]
Filename: "{app}\PeerBurrow.exe"; Description: "{cm:LaunchProgram,PeerBurrow}"; Flags: nowait postinstall skipifsilent
