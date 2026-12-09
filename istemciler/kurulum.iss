; Inno Setup betiği: "Kurulum" (setup) .exe üretir. Parametreler iş akışından gelir.
#ifndef Ad
  #define Ad "Etimokart"
#endif
#ifndef Exe
  #define Exe "Etimokart.exe"
#endif
#ifndef Kaynak
  #define Kaynak "pc\dist"
#endif
#ifndef Cikti
  #define Cikti "cikti"
#endif

[Setup]
AppId={{B7C1E0A2-5E7D-4C55-9D55-{#Ad}}
AppName={#Ad}
AppVersion=1.0
AppPublisher=Etimokart
DefaultDirName={autopf}\{#Ad}
DefaultGroupName={#Ad}
OutputDir={#Cikti}
OutputBaseFilename={#Ad}-Kurulum
Compression=lzma2
SolidCompression=yes
PrivilegesRequiredOverridesAllowed=dialog
DisableProgramGroupPage=yes
UninstallDisplayName={#Ad}

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"

[Tasks]
Name: "masaustu"; Description: "Masaüstüne kısayol oluştur"; GroupDescription: "Ek görevler:"

[Files]
Source: "{#Kaynak}\{#Exe}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#Ad}"; Filename: "{app}\{#Exe}"
Name: "{autodesktop}\{#Ad}"; Filename: "{app}\{#Exe}"; Tasks: masaustu

[Run]
Filename: "{app}\{#Exe}"; Description: "{#Ad} uygulamasını başlat"; Flags: nowait postinstall skipifsilent
