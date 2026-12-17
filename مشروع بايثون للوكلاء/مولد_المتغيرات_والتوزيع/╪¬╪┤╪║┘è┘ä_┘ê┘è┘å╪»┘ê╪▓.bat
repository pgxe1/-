@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -c "import playwright" 2>nul || (
  echo Installing Playwright...
  python -m pip install playwright
  python -m playwright install chromium
)
python app.py
pause
