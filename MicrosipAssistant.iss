[Setup]
AppId=MicrosipAssistantV1
AppName=Microsip Assistant
AppVersion=2.2.0
DefaultDirName={localappdata}\Programs\Microsip Assistant
DefaultGroupName=Microsip Assistant
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=output
OutputBaseFilename=MicrosipAssistant_Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\MicrosipAssistant.exe
CloseApplications=yes
[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
[Tasks]
Name: "desktopicon"; Description: "Crear un acceso directo en el escritorio"; GroupDescription: "Accesos directos:"
[Files]
Source: "dist\MicrosipAssistant\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "LEEME.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "catalogo_ejemplo.txt"; DestDir: "{app}\Ejemplos"; Flags: ignoreversion
Source: "conteos_ejemplo.txt"; DestDir: "{app}\Ejemplos"; Flags: ignoreversion
Source: "clasificar_ejemplo.txt"; DestDir: "{app}\Ejemplos"; Flags: ignoreversion
[Icons]
Name: "{group}\Microsip Assistant"; Filename: "{app}\MicrosipAssistant.exe"
Name: "{userdesktop}\Microsip Assistant"; Filename: "{app}\MicrosipAssistant.exe"; Tasks: desktopicon
[Run]
Filename: "{app}\MicrosipAssistant.exe"; Description: "Abrir Microsip Assistant"; Flags: nowait postinstall skipifsilent
