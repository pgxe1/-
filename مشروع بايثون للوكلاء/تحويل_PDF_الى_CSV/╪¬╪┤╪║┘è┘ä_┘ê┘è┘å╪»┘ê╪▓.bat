@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -c "import flask, pdfplumber" 2>nul || python -m pip install -r requirements.txt
python pdf_to_csv.py
pause
