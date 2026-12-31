#ifndef AppVersion
  #error AppVersion must be supplied by the build script.
#endif
#ifndef SourceDir
  #error SourceDir must be supplied by the build script.
#endif
#ifndef OutputDir
  #error OutputDir must be supplied by the build script.
#endif
#ifndef InstallId
  #define InstallId "{{A927E0D7-9D3A-491F-BEF5-EB84E8EA134C}"
#endif

[Setup]
AppId={#InstallId}
AppName=DreamApp
AppVersion={#AppVersion}
AppPublisher=DreamApp
DefaultDirName={localappdata}\Programs\DreamPad
DefaultGroupName=DreamApp
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=..\LICENSE
SetupIconFile=..\desktop\dreampad\assets\dreampad-small.ico
UninstallDisplayIcon={app}\DreamPad.exe
OutputDir={#OutputDir}
OutputBaseFilename=DreamApp-Setup-{#AppVersion}-x64
Compression=lzma2
SolidCompression=yes
CloseApplications=yes
RestartApplications=no
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "polish"; MessagesFile: "compiler:Languages\Polish.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\DreamApp"; Filename: "{app}\DreamPad.exe"
Name: "{autodesktop}\DreamApp"; Filename: "{app}\DreamPad.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\DreamPad.exe"; Description: "{cm:LaunchProgram,DreamApp}"; Flags: nowait postinstall skipifsilent
