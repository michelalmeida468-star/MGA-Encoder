@echo off
cd /d "%~dp0"
if not exist .venv ( python -m venv .venv & call .venv\Scripts\activate.bat & pip install -r requirements.txt & pip install PyAudioWPatch ) else ( call .venv\Scripts\activate.bat )
where ffmpeg >nul 2>nul || echo AVISO: ffmpeg.exe nao esta no PATH nem nesta pasta.
python main.py
