; Instalador do MGA Encoder (Inno Setup 6)
; Este arquivo está em UTF-8 com BOM (necessário para os acentos saírem corretos).

; Autor (aparece na página "Sobre" do instalador)
#define AutorNome "Michel Gomes"

; Versão do programa (mantenha igual a version.py). Ignora o valor enviado pelo GitHub para a versão ficar fixa.
#ifdef AppVersion
  #undef AppVersion
#endif
#define AppVersion "4.0.0"

[Setup]
AppId={{30F6AC73-FD20-4A40-883A-F4EB231DEC4A}
AppName=MGA Encoder
AppVersion={#AppVersion}
VersionInfoVersion={#AppVersion}.0
VersionInfoProductName=MGA Encoder
AppPublisher={#AutorNome}
DefaultDirName={autopf}\MGA Encoder
DefaultGroupName=MGA Encoder
DisableDirPage=no
DisableProgramGroupPage=yes
OutputDir=installer_out
OutputBaseFilename=MGAEncoder-Setup
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=4
WizardStyle=modern
WizardImageFile=wizard_banner.bmp
WizardSmallImageFile=wizard_small.bmp
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
PrivilegesRequired=lowest
UninstallDisplayName=MGA Encoder
UninstallDisplayIcon={app}\MGAEncoder.exe
SetupIconFile=icon.ico
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar um atalho na Área de Trabalho"; GroupDescription: "Atalhos:"; Flags: unchecked
Name: "autostart"; Description: "Iniciar o MGA Encoder junto com o Windows (minimizado na bandeja)"; GroupDescription: "Inicialização:"

[Files]
Source: "dist\MGAEncoder\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "about_icon.bmp"; Flags: dontcopy

[Icons]
Name: "{group}\MGA Encoder"; Filename: "{app}\MGAEncoder.exe"
Name: "{group}\Desinstalar MGA Encoder"; Filename: "{uninstallexe}"
Name: "{autodesktop}\MGA Encoder"; Filename: "{app}\MGAEncoder.exe"; Tasks: desktopicon

[InstallDelete]
; limpeza de restos do nome antigo "Radio Encoder" (se existirem)
Type: files; Name: "{autodesktop}\Radio Encoder.lnk"
Type: files; Name: "{autoprograms}\Radio Encoder\Radio Encoder.lnk"

[Registry]
; remove a inicialização automática do nome antigo (evita abrir duas cópias)
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "RadioEncoder"; Flags: deletevalue
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "MGAEncoder"; ValueData: """{app}\MGAEncoder.exe"" --minimized"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\MGAEncoder.exe"; Description: "Abrir o MGA Encoder agora"; Flags: nowait postinstall skipifsilent

[Code]
{ Página "Sobre", mostrada logo depois de escolher a pasta de instalação }
procedure InitializeWizard;
var
  AboutPage: TWizardPage;
  Img: TBitmapImage;
  Title, Body: TNewStaticText;
begin
  AboutPage := CreateCustomPage(wpSelectDir, 'Sobre o MGA Encoder', 'Quem desenvolveu e como você pode usar');

  ExtractTemporaryFile('about_icon.bmp');
  Img := TBitmapImage.Create(AboutPage);
  Img.Parent := AboutPage.Surface;
  Img.Left := 0;
  Img.Top := ScaleY(4);
  Img.Width := ScaleX(96);
  Img.Height := ScaleY(96);
  Img.Stretch := True;
  Img.Bitmap.LoadFromFile(ExpandConstant('{tmp}\about_icon.bmp'));

  Title := TNewStaticText.Create(AboutPage);
  Title.Parent := AboutPage.Surface;
  Title.Left := ScaleX(112);
  Title.Top := ScaleY(8);
  Title.Font.Style := [fsBold];
  Title.Font.Size := 14;
  Title.Caption := 'MGA Encoder';

  Body := TNewStaticText.Create(AboutPage);
  Body.Parent := AboutPage.Surface;
  Body.Left := ScaleX(112);
  Body.Top := ScaleY(44);
  Body.Width := AboutPage.SurfaceWidth - Body.Left;
  Body.AutoSize := False;
  Body.WordWrap := True;
  Body.Height := ScaleY(220);
  Body.Caption :=
    'Este programa foi desenvolvido por {#AutorNome}.' + #13#10 + #13#10 +
    'É de livre uso: você pode instalar, usar, copiar e compartilhar gratuitamente.' + #13#10 + #13#10 +
    'REQUISITOS MÍNIMOS (Windows 64 bits):' + #13#10 +
    '• Processador de 2 GHz com 2 núcleos' + #13#10 +
    '• 1 GB de memória RAM disponível' + #13#10 +
    '• 1 GB de espaço disponível em disco' + #13#10 +
    'Sistemas suportados: Windows 10 e Windows 11, ambos de 64 bits.' + #13#10 + #13#10 +
    'Clique em Avançar para continuar a instalação.';
end;
