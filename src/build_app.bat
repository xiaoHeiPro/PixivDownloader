@echo off
rem One-click build: package the GUI into PixivDownloader.exe (project root)
cd /d "%~dp0"
pip install -r requirements.txt
pyinstaller --noconfirm --onefile --windowed --name PixivDownloader ^
  --collect-data customtkinter --distpath ".." --workpath build --specpath build main.py
echo.
echo Done: ..\PixivDownloader.exe
pause