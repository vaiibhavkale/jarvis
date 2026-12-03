; Inno Setup script: wraps dist\Jarvis (built by PyInstaller) into JarvisSetup.exe.
; Installs per user, so no administrator rights are needed.
; The speech models (recognition, voice, voice matching, noise removal) are included, so Jarvis works
; on first start without downloading anything. The local AI models live in Ollama and are checked
; (and fetched if missing) by setup-ollama.ps1 at the end of setup.
; Build with /DPersonal=1 to also carry over this PC's voice print, memory and setup state.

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
Source: "setup-ollama.ps1"; DestDir: "{app}"; Flags: ignoreversion
; Speech models. Model files hardly compress, so they are stored as they are (much faster to build).
Source: "..\models\*"; Excludes: "*.part,*.tar.bz2,*.tmp"; DestDir: "{localappdata}\Jarvis\models"; Flags: onlyifdoesntexist recursesubdirs createallsubdirs nocompression
#ifdef Personal
; This PC's own setup: the owner's voice print, long-term memory and onboarding state.
Source: "..\voice.json"; DestDir: "{localappdata}\Jarvis"; Flags: onlyifdoesntexist skipifsourcedoesntexist
Source: "..\memory.db"; DestDir: "{localappdata}\Jarvis"; Flags: onlyifdoesntexist skipifsourcedoesntexist
Source: "..\state.json"; DestDir: "{localappdata}\Jarvis"; Flags: onlyifdoesntexist skipifsourcedoesntexist
#endif

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\Jarvis.exe"
Name: "{group}\{#AppName} setup wizard"; Filename: "{app}\Jarvis.exe"; Parameters: "--setup"
Name: "{group}\Set up local AI (Ollama)"; Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\setup-ollama.ps1"""
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\Jarvis.exe"; Tasks: desktopicon

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\setup-ollama.ps1"""; Description: "Check Ollama and the local AI models (Qwen 4B, Gemma 12B, Qwen 27B)"; Flags: postinstall skipifsilent
Filename: "{app}\Jarvis.exe"; Description: "Start {#AppName} now"; Flags: nowait postinstall skipifsilent

[Registry]
; Jarvis adds this value itself when "Start when Windows starts" is ticked; remove it on uninstall.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "Jarvis"; Flags: dontcreatekey uninsdeletevalue

[UninstallDelete]
; Settings, logs and the downloaded speech models.
Type: filesandordirs; Name: "{localappdata}\Jarvis"
