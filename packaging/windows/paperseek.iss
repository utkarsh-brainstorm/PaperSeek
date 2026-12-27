; PaperSeek Lightweight Windows Installer Script (Inno Setup)
#ifndef MyAppVersion
  #define MyAppVersion "1.1.0"
#endif

[Setup]
AppId={{8D4F63B2-6C15-4A1E-9B72-7C8E2F4A9D01}
AppName=PaperSeek
AppVersion={#MyAppVersion}
AppVerName=PaperSeek {#MyAppVersion}
AppPublisher=PaperSeek Project
DefaultDirName={autopf}\PaperSeek
DefaultGroupName=PaperSeek
AllowNoIcons=yes
OutputDir=..\..\dist_installer
OutputBaseFilename=PaperSeek-Setup-{#MyAppVersion}-win64
SetupIconFile=..\..\desktop\assets\paperseek.ico
UninstallDisplayIcon={app}\PaperSeek.exe
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\..\dist\PaperSeek\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\PaperSeek"; Filename: "{app}\PaperSeek.exe"; IconFilename: "{app}\_internal\desktop\assets\paperseek.ico"
Name: "{group}\Uninstall PaperSeek"; Filename: "{uninstallexe}"
Name: "{autodesktop}\PaperSeek"; Filename: "{app}\PaperSeek.exe"; IconFilename: "{app}\_internal\desktop\assets\paperseek.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\PaperSeek.exe"; Description: "{cm:LaunchProgram,PaperSeek}"; Flags: nowait postinstall skipifsilent
