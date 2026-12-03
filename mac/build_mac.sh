#!/usr/bin/env bash
# Build "Exhibit Dock.app" and a .dmg on a Mac: run from the repository root.
#   needs: Python 3.12+, Node 20+ (npm). Output: dist/Exhibit Dock.app, dist/Exhibit-Dock.dmg
# The app is not signed: on first open, right-click it and choose Open.
set -euo pipefail
cd "$(dirname "$0")/.."

python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt -r mac/requirements.txt

(cd exhibit_dock/frontend && npm ci --no-audit --no-fund && npm run build)

.venv/bin/pyinstaller --noconfirm --clean --windowed \
  --name "Exhibit Dock" \
  --osx-bundle-identifier io.github.exhibitdock \
  --paths . \
  --collect-submodules exhibit_dock \
  --collect-submodules uvicorn \
  --collect-data reportlab \
  --add-data "exhibit_dock/frontend/dist:frontend/dist" \
  --add-data "fonts:fonts" \
  mac/exhibit_dock_app.py

rm -f dist/Exhibit-Dock.dmg
hdiutil create -volname "Exhibit Dock" -srcfolder "dist/Exhibit Dock.app" -ov -format UDZO dist/Exhibit-Dock.dmg
echo "Built dist/Exhibit Dock.app and dist/Exhibit-Dock.dmg"
