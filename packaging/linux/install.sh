#!/usr/bin/env bash
set -euo pipefail

# PaperSeek Lightweight Linux Installer
# Installs application runtime without bundling heavy OCR weights (downloaded on demand in Settings).

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

INSTALL_BASE="${PAPERSEEK_INSTALL_DIR:-$HOME/.local/opt/paperseek}"
BIN_LINK="${HOME}/.local/bin/paperseek"
ICON_BASE="${HOME}/.local/share/icons/hicolor"
DESKTOP_FILE="${HOME}/.local/share/applications/paperseek.desktop"

echo "Installing PaperSeek to ${INSTALL_BASE}..."
mkdir -p "$INSTALL_BASE" "$HOME/.local/bin" "$HOME/.local/share/applications"

rsync -a --delete \
  --exclude '.git' \
  --exclude '.venv' \
  --exclude 'data' \
  --exclude 'android/app/build' \
  --exclude 'android/.gradle' \
  --exclude 'frontend/node_modules' \
  --exclude '__pycache__' \
  "$REPO_ROOT/" "$INSTALL_BASE/"

if [ -x "$INSTALL_BASE/.venv/bin/python" ]; then
  VENV_PY="$INSTALL_BASE/.venv/bin/python"
elif [ -x "$REPO_ROOT/.venv/bin/python" ]; then
  echo "Creating lightweight runtime virtualenv..."
  python3 -m venv "$INSTALL_BASE/.venv"
  VENV_PY="$INSTALL_BASE/.venv/bin/python"
  "$VENV_PY" -m pip install --upgrade pip >/dev/null
  "$VENV_PY" -m pip install -r "$INSTALL_BASE/requirements.txt"
else
  python3 -m venv "$INSTALL_BASE/.venv"
  VENV_PY="$INSTALL_BASE/.venv/bin/python"
  "$VENV_PY" -m pip install --upgrade pip
  "$VENV_PY" -m pip install -r "$INSTALL_BASE/requirements.txt"
fi

cat > "$BIN_LINK" <<EOF
#!/usr/bin/env bash
export PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True
export FLAGS_allocator_strategy=auto_growth
exec "$INSTALL_BASE/.venv/bin/python" "$INSTALL_BASE/desktop/launcher.py" "\$@"
EOF
chmod +x "$BIN_LINK"

for sz in 64 128 256 512; do
  if [ -f "$INSTALL_BASE/desktop/assets/paperseek_${sz}.png" ]; then
    mkdir -p "${ICON_BASE}/${sz}x${sz}/apps"
    cp "$INSTALL_BASE/desktop/assets/paperseek_${sz}.png" "${ICON_BASE}/${sz}x${sz}/apps/paperseek.png"
  fi
done
if [ -f "$INSTALL_BASE/desktop/assets/paperseek.svg" ]; then
  mkdir -p "${ICON_BASE}/scalable/apps"
  cp "$INSTALL_BASE/desktop/assets/paperseek.svg" "${ICON_BASE}/scalable/apps/paperseek.svg"
fi

cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=PaperSeek
Comment=Intelligent Local Document Search Engine
Exec=${BIN_LINK}
Icon=paperseek
Terminal=false
Categories=Office;Utility;
StartupWMClass=PaperSeek
EOF

command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$HOME/.local/share/applications" || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t "$ICON_BASE" || true

echo "PaperSeek installed cleanly!"
echo "Launch from application menu or run: paperseek"
