@echo off
setlocal
cd /d "%~dp0"
echo === MGA Encoder - gerando o programa e o instalador ===

where python >nul 2>nul
if errorlevel 1 goto :nopython

if not exist .venv python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
if errorlevel 1 goto :fail

if exist ffmpeg.exe goto :havefmpeg
echo Baixando o FFmpeg...
powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' -OutFile ffmpeg.zip; Expand-Archive ffmpeg.zip -DestinationPath ffmpeg_tmp -Force; Get-ChildItem ffmpeg_tmp -Recurse -Filter ffmpeg.exe | Select-Object -First 1 | Copy-Item -Destination .\ffmpeg.exe; Remove-Item ffmpeg.zip,ffmpeg_tmp -Recurse -Force"
:havefmpeg
if not exist ffmpeg.exe goto :noffmpeg

pyinstaller --noconfirm --clean --onedir --windowed --name MGAEncoder --icon icon.ico --add-binary "ffmpeg.exe;." --add-data "icon.png;." --collect-all pedalboard --collect-all sounddevice --collect-all _sounddevice_data --collect-all pyaudiowpatch main.py
if errorlevel 1 goto :fail

set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" for /f "delims=" %%I in ('where ISCC.exe 2^>nul') do set "ISCC=%%I"
if not exist "%ISCC%" goto :noinno

for /f "delims=" %%V in ('python -c "from version import __version__; print(__version__)"') do set "APP_VERSION=%%V"
if not defined APP_VERSION goto :fail
"%ISCC%" "/DAppVersion=%APP_VERSION%" installer.iss
if errorlevel 1 goto :fail
echo.
echo Pronto! Instalador: installer_out\MGAEncoder-Setup.exe
goto :end

:noinno
echo.
echo Programa gerado em dist\MGAEncoder\MGAEncoder.exe
echo Para criar tambem o INSTALADOR, instale o Inno Setup 6 (jrsoftware.org/isdl.php) e rode este arquivo de novo.
goto :end

:nopython
echo Python nao encontrado. Instale o Python 3.10 a 3.12 em https://www.python.org/downloads/ (marque "Add python.exe to PATH").
goto :end
:noffmpeg
echo Nao consegui baixar o FFmpeg. Baixe o ffmpeg.exe manualmente e coloque nesta pasta.
goto :end
:fail
echo Ocorreu um erro. Veja as mensagens acima.
:end
pause
