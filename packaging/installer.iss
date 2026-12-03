; Inno Setup script: wraps dist\Jarvis (built by PyInstaller) into JarvisSetup.exe.
; Installs per user, so no administrator rights are needed.

#define AppName "Jarvis"
#ifndef AppVersion
  #define AppVersion "0.2.0"
#endif

[Setup]
AppId={{6B0F4C1E-9D0B-4E0C-9A51-5C8A3E2F7B11}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Jarvis
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=JarvisSetup-{#AppVersion}
SetupIconFile=jarvis.ico
UninstallDisplayIcon={app}\Jarvis.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Lets setup and uninstall ask a running Jarvis to close first.
AppMutex=JarvisAssistantSingleInstance
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\Jarvis\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\docs\INSTALL.md"; DestDir: "{app}"; DestName: "Manual.md"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\Jarvis.exe"
Name: "{group}\{#AppName} setup wizard"; Filename: "{app}\Jarvis.exe"; Parameters: "--setup"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\Jarvis.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Jarvis.exe"; Description: "Start {#AppName} now"; Flags: nowait postinstall skipifsilent

[Registry]
; Jarvis adds this value itself when "Start when Windows starts" is ticked; remove it on uninstall.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "Jarvis"; Flags: dontcreatekey uninsdeletevalue

[UninstallDelete]
; Settings, logs and the downloaded speech models.
Type: filesandordirs; Name: "{localappdata}\Jarvis"
