#!/bin/sh
# Adds Proof-Press to the Zorin app menu. Run once (and again after updates):  sh install.sh
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HOME/.local/share/applications" "$HOME/.local/share/icons/hicolor/256x256/apps" "$HOME/.local/share/icons/hicolor/64x64/apps"
cp "$here/assets/proof-press-256.png" "$HOME/.local/share/icons/hicolor/256x256/apps/proof-press.png"
cp "$here/assets/proof-press-64.png" "$HOME/.local/share/icons/hicolor/64x64/apps/proof-press.png"
cat > "$HOME/.local/share/applications/proof-press.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Proof-Press
Comment=Proofread OCR'd newspaper clippings next to the image
Exec=python3 "$here/review_clippings.py"
Icon=$HOME/.local/share/icons/hicolor/256x256/apps/proof-press.png
Terminal=false
Categories=Office;TextTools;
StartupWMClass=Proof-press
StartupNotify=true
DESK
chmod +x "$HOME/.local/share/applications/proof-press.desktop"
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null
gtk-update-icon-cache -f "$HOME/.local/share/icons/hicolor" 2>/dev/null
echo "Done. Close Proof-Press, unpin any old Proof-Press icon from the dock, open it again from the app menu, then pin it."
