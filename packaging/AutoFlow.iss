#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef OutputBaseFilename
  #define OutputBaseFilename "AutoFlow-Setup-1.0.0"
#endif

[Setup]
AppId={{40660E7B-2B0C-41C0-944E-26DB0574137D}
AppName=AutoFlow
AppVersion={#AppVersion}
AppVerName=AutoFlow {#AppVersion}
AppPublisher=AutoFlow
AppPublisherURL=https://github.com/LFELKEEA/AutoFlow
AppSupportURL=https://github.com/LFELKEEA/AutoFlow/issues
AppUpdatesURL=https://github.com/LFELKEEA/AutoFlow
DefaultDirName={code:GetDefaultDir}
DefaultGroupName=AutoFlow
DisableProgramGroupPage=yes
DisableDirPage=no
UsePreviousAppDir=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename={#OutputBaseFilename}
SetupIconFile=..\assets\autoflow.ico
UninstallDisplayIcon={app}\assets\autoflow.ico
UninstallDisplayName=AutoFlow 浏览器流程自动化
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
MinVersion=10.0
AppMutex=Local\AutoFlow_SingleInstance_v1
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#AppVersion}.0
VersionInfoProductName=AutoFlow
VersionInfoDescription=AutoFlow 安装程序
VersionInfoCompany=AutoFlow

[Languages]
Name: "zh"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: unchecked

[Files]
Source: "..\build\payload\config.json"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "..\build\payload\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "\config.json"

[Icons]
Name: "{group}\AutoFlow"; Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\app.py"""; WorkingDir: "{app}"; IconFilename: "{app}\assets\autoflow.ico"; Comment: "管理并运行浏览器自动化流程"
Name: "{group}\打开自动化浏览器"; Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\browser.py"""; WorkingDir: "{app}"; IconFilename: "{app}\assets\autoflow.ico"; Comment: "只打开自动化浏览器，不启动界面"
Name: "{group}\卸载 AutoFlow"; Filename: "{uninstallexe}"
Name: "{autodesktop}\AutoFlow"; Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\app.py"""; WorkingDir: "{app}"; IconFilename: "{app}\assets\autoflow.ico"; Comment: "管理并运行浏览器自动化流程"; Tasks: desktopicon

[Run]
Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\app.py"""; WorkingDir: "{app}"; Description: "立即启动 AutoFlow"; Flags: nowait postinstall skipifsilent

[Code]
function GetDefaultDir(Param: string): string;
begin
  { 默认安装到 D 盘；没有 D 盘时退回当前用户的程序目录 }
  if DirExists('D:\') then
    Result := 'D:\AutoFlow'
  else
    Result := ExpandConstant('{localappdata}\Programs\AutoFlow');
end;
