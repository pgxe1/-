#!/bin/sh
cd "$(dirname "$0")"
python3 -c "import playwright" 2>/dev/null || { python3 -m pip install playwright && python3 -m playwright install chromium; }
python3 app.py
