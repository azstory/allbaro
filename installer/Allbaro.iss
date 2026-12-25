#define AppName "올바로 계량증명서 도우미"
#define AppVersion "1.22"

[Setup]
AppId={{A213E816-42E3-4A0D-A71D-34A431F1239E}
AppName={#AppName}
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\Allbaro
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
OutputDir=..\dist
OutputBaseFilename=Allbaro-Setup
UninstallDisplayIcon={app}\Allbaro.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Tasks]
Name: "desktopicons"; Description: "바탕 화면에 바로가기 추가"; GroupDescription: "바로가기"; Flags: unchecked

[Files]
Source: "..\dist\Allbaro\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\올바로 AI 판독판"; Filename: "{app}\Allbaro.exe"; WorkingDir: "{app}"
Name: "{group}\올바로 수동 입력판"; Filename: "{app}\Allbaro.exe"; Parameters: "--manual"; WorkingDir: "{app}"
Name: "{group}\올바로 제거"; Filename: "{uninstallexe}"
Name: "{userdesktop}\올바로 AI 판독판"; Filename: "{app}\Allbaro.exe"; WorkingDir: "{app}"; Tasks: desktopicons
Name: "{userdesktop}\올바로 수동 입력판"; Filename: "{app}\Allbaro.exe"; Parameters: "--manual"; WorkingDir: "{app}"; Tasks: desktopicons
