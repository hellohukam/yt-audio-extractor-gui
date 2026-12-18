; Inno Setup Script for Hukam YT MP3 Downloader Pro v2.0.0

#define MyAppName "Hukam YT MP3 Downloader Pro"
#define MyAppVersion "2.0.0"
#define MyAppPublisher "Hukam Labs"
#define MyAppURL "https://labs.likehukam.com/"
#define MyAppExeName "HukamYTMP3Downloader.exe"

[Setup]
AppId={{8F54B2A9-4D1E-4C89-9E71-22F1A8C3B102}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL=https://github.com/hellohukam/yt-audio-extractor-gui
AppUpdatesURL=https://github.com/hellohukam/yt-audio-extractor-gui/releases
DefaultDirName={autopf}\Hukam YT MP3 Downloader Pro
DefaultGroupName={#MyAppName}
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=releases
OutputBaseFilename=HukamYTMP3Downloader-Setup-v2.0.0
SetupIconFile=assets\icon.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "assets\icon.ico"; DestDir: "{app}\assets"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\assets\icon.ico"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\assets\icon.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
