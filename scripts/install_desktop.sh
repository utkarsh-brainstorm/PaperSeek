#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
DESKTOP_DIR="$DATA_HOME/applications"
ICON_BASE="$DATA_HOME/icons/hicolor"

mkdir -p "$DESKTOP_DIR" \
  "$ICON_BASE/64x64/apps" \
  "$ICON_BASE/128x128/apps" \
  "$ICON_BASE/256x256/apps" \
  "$ICON_BASE/512x512/apps" \
  "$ICON_BASE/scalable/apps"

cp "$APP_DIR/desktop/assets/paperseek_64.png" "$ICON_BASE/64x64/apps/paperseek.png"
cp "$APP_DIR/desktop/assets/paperseek_128.png" "$ICON_BASE/128x128/apps/paperseek.png"
cp "$APP_DIR/desktop/assets/paperseek_256.png" "$ICON_BASE/256x256/apps/paperseek.png"
cp "$APP_DIR/desktop/assets/paperseek_512.png" "$ICON_BASE/512x512/apps/paperseek.png"
cp "$APP_DIR/desktop/assets/paperseek.svg" "$ICON_BASE/scalable/apps/paperseek.svg"

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "$ICON_BASE" >/dev/null 2>&1 || true
fi

cat > "$DESKTOP_DIR/paperseek.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=PaperSeek
Comment=Intelligent Local Document Search Engine
Exec=$APP_DIR/paperseek.sh
Path=$APP_DIR
Icon=$ICON_BASE/256x256/apps/paperseek.png
Terminal=false
Categories=Office;Utility;
StartupWMClass=PaperSeek
EOF

chmod +x "$APP_DIR/paperseek.sh" "$DESKTOP_DIR/paperseek.desktop"
echo "Installed desktop entry & icons at: $DESKTOP_DIR/paperseek.desktop"
