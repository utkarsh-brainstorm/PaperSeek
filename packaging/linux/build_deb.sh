#!/usr/bin/env bash
set -euo pipefail

# Package a PyInstaller dist/PaperSeek directory into a lightweight Debian (.deb) package.
# Heavy OCR models are NOT bundled; users configure CPU/GPU & download ~13 MB models inside the app.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
VERSION="${1:-1.1.0}"
VERSION="${VERSION#v}"

DIST_DIR="${REPO_ROOT}/dist/PaperSeek"
if [ ! -d "$DIST_DIR" ]; then
  echo "ERROR: Expected PyInstaller output at $DIST_DIR" >&2
  exit 1
fi

OUT_DIR="${REPO_ROOT}/dist_installer"
PKG_ROOT="${REPO_ROOT}/build/deb_pkg"
rm -rf "$PKG_ROOT"
mkdir -p "$OUT_DIR" "$PKG_ROOT/DEBIAN" \
  "$PKG_ROOT/opt/paperseek" \
  "$PKG_ROOT/usr/bin" \
  "$PKG_ROOT/usr/share/applications" \
  "$PKG_ROOT/usr/share/icons/hicolor/scalable/apps"

cp -a "$DIST_DIR/." "$PKG_ROOT/opt/paperseek/"

for sz in 64 128 256 512; do
  if [ -f "${REPO_ROOT}/desktop/assets/paperseek_${sz}.png" ]; then
    mkdir -p "$PKG_ROOT/usr/share/icons/hicolor/${sz}x${sz}/apps"
    cp "${REPO_ROOT}/desktop/assets/paperseek_${sz}.png" "$PKG_ROOT/usr/share/icons/hicolor/${sz}x${sz}/apps/paperseek.png"
  fi
done
cp "${REPO_ROOT}/desktop/assets/paperseek.svg" "$PKG_ROOT/usr/share/icons/hicolor/scalable/apps/paperseek.svg"

cat > "$PKG_ROOT/usr/bin/paperseek" <<'EOF'
#!/usr/bin/env bash
export PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True
export FLAGS_allocator_strategy=auto_growth
exec /opt/paperseek/PaperSeek "$@"
EOF
chmod 755 "$PKG_ROOT/usr/bin/paperseek"

cat > "$PKG_ROOT/usr/share/applications/paperseek.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=PaperSeek
Comment=Intelligent Local Document Search Engine
Exec=/usr/bin/paperseek
Icon=paperseek
Terminal=false
Categories=Office;Utility;
StartupWMClass=PaperSeek
EOF

cat > "$PKG_ROOT/DEBIAN/control" <<EOF
Package: paperseek
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: amd64
Maintainer: PaperSeek Project
Description: Intelligent local-first offline document OCR and visual search engine
 PaperSeek digitizes and indexes physical scanned PDFs and photos locally
 using SQLite FTS5 and on-demand Hindi/English OCR models.
EOF

DEB_FILE="${OUT_DIR}/PaperSeek-${VERSION}-linux-amd64.deb"
dpkg-deb --build "$PKG_ROOT" "$DEB_FILE"
echo "Built Debian package: $DEB_FILE"
