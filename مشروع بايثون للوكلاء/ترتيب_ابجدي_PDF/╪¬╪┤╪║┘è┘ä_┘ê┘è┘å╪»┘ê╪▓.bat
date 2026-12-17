@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -c "import flask, playwright" 2>nul || (
  python -m pip install -r requirements.txt
  python -m playwright install chromium
)
python sort_to_pdf.py
pause
