#!/bin/sh
# Get More by AArpotech1 - installer. Builds the program on install:
# installs the getmore package, then builds the standalone GetMore
# program with PyInstaller (the same recipe as the CI build).
set -e
cd "$(dirname "$0")"
PY=python3
if python3 -m venv .venv >/dev/null 2>&1; then
  . .venv/bin/activate
  PY=python
fi
$PY -m pip install -q --upgrade pip
$PY -m pip install -q .
$PY -m pip install -q pyinstaller
$PY -m PyInstaller --noconfirm --clean --onefile --windowed --name GetMore run_getmore.py
echo "Get More built: dist/GetMore (run it, or run: python -m getmore)"
