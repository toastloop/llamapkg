; Inno Setup script for LlamaPkg (Windows x64)
#ifndef AppVersion
  #define AppVersion "0.2.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\build-win\dist\LlamaPkg"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\dist-windows"
#endif
#ifndef IconFile
  #define IconFile "..\..\build-win\LlamaPkg.ico"
#endif

[Setup]
AppId={{io.github.toastloop.LlamaPkg}}
AppName=LlamaPkg
AppVersion={#AppVersion}
AppPublisher=toastloop
AppPublisherURL=https://github.com/toastloop/llamapkg
AppSupportURL=https://github.com/toastloop/llamapkg/issues
DefaultDirName={autopf}\LlamaPkg
DefaultGroupName=LlamaPkg
AllowNoIcons=yes
LicenseFile=..\..\LICENSE
OutputDir={#OutputDir}
OutputBaseFilename=LlamaPkg-{#AppVersion}-windows-x64-setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\LlamaPkg.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\LlamaPkg"; Filename: "{app}\LlamaPkg.exe"
Name: "{group}\{cm:UninstallProgram,LlamaPkg}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\LlamaPkg"; Filename: "{app}\LlamaPkg.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\LlamaPkg.exe"; Description: "{cm:LaunchProgram,LlamaPkg}"; Flags: nowait postinstall skipifsilent
