; PulseCast 心率工坊 安装包脚本（Inno Setup 6.7+）
; 由 `python packaging/build.py` 调用，或手动执行：
;   "ISCC.exe" packaging\PulseCast.iss
; 产物：dist\PulseCast-Setup-2.1.0.exe
; 安装目录：%LOCALAPPDATA%\Programs\PulseCast（当前用户，无需管理员权限）
; 说明：
;   - 全部依赖、web/ 页面、资源、“用法看这里.txt”与 LICENSE / THIRD_PARTY_NOTICES.md 均打包进安装包。
;   - pulsecast_config.json / workout_history.json 在安装目录运行时生成，不在 [Files] 中，
;     升级和卸载时都会保留用户配置与运动历史。

#define MyAppName "PulseCast 心率工坊"
#define MyAppVersion "2.1.0"
#define MyAppPublisher "PulseCast"
#define MyAppExeName "PulseCast.exe"

[Setup]
; AppId 唯一标识本应用（升级安装识别同一程序，请勿随意修改）
AppId={{B6F5D0A8-3F82-4C8E-9E5A-2F7C41A9D3B1}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppComments=小米手环心率广播接收与直播叠加控制台
DefaultDirName={localappdata}\Programs\PulseCast
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=PulseCast-Setup-{#MyAppVersion}
SetupIconFile=..\pulsecast\assets\pulsecast.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
LanguageDetectionMethod=uilanguage
ShowLanguageDialog=auto
VersionInfoVersion=2.1.0.0
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription=PulseCast 心率工坊安装程序

[Languages]
Name: "chinesesimp"; MessagesFile: "ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
Source: "..\dist\PulseCast\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\用法看这里.txt"; DestDir: "{app}"; Flags: ignoreversion isreadme
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\用法说明"; Filename: "{app}\用法看这里.txt"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
