; Установщик AI Clips Studio (Inno Setup 6). Собирается командой build.bat.
#define AppName "AI Clips Studio"
#define AppVersion "1.0.0"
#define AppExe "AI_Clips_Studio.exe"

[Setup]
AppId={{6C1C2F4E-8B57-4C1F-9A55-2B7A3E5D9C11}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=AI Clips Studio
DefaultDirName={localappdata}\Programs\AI Clips Studio
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
OutputDir=Output
OutputBaseFilename=AI_Clips_Studio_Setup
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/ultra64
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
DisableProgramGroupPage=yes

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; GroupDescription: "Ярлыки:"

[Files]
Source: "..\dist\AI_Clips_Studio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Запустить {#AppName}"; Flags: nowait postinstall skipifsilent
