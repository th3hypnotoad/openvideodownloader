#!/usr/bin/env bash
set -euo pipefail

APP_ID="io.github.openvideodownloader.App"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ICON_SVG_SRC="${SCRIPT_DIR}/assets/${APP_ID}.svg"
ICON_PNG_SRC="${SCRIPT_DIR}/assets/${APP_ID}.png"

ICON_SVG_DIR="${HOME}/.local/share/icons/hicolor/scalable/apps"
ICON_PNG_DIR="${HOME}/.local/share/icons/hicolor/256x256/apps"
PIXMAPS_DIR="${HOME}/.local/share/pixmaps"
APPS_DIR="${HOME}/.local/share/applications"
PYTHON_BIN="$(command -v python3)"

mkdir -p "${ICON_SVG_DIR}" "${ICON_PNG_DIR}" "${PIXMAPS_DIR}" "${APPS_DIR}"
install -m 644 "${ICON_SVG_SRC}" "${ICON_SVG_DIR}/${APP_ID}.svg"
install -m 644 "${ICON_PNG_SRC}" "${ICON_PNG_DIR}/${APP_ID}.png"
install -m 644 "${ICON_PNG_SRC}" "${PIXMAPS_DIR}/${APP_ID}.png"

ICON_DEST="${ICON_PNG_DIR}/${APP_ID}.png"

cat > "${APPS_DIR}/${APP_ID}.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Open Video Downloader
GenericName=Video Downloader
Comment=Download videos and audio from YouTube, Instagram, and 1,000+ link-based sites
Exec=${PYTHON_BIN} ${SCRIPT_DIR}/run.py
Path=${SCRIPT_DIR}
Icon=${ICON_DEST}
Terminal=false
Categories=AudioVideo;Video;
Keywords=video;youtube;instagram;download;yt-dlp;media;
StartupNotify=true
StartupWMClass=${APP_ID}
EOF

chmod 755 "${APPS_DIR}/${APP_ID}.desktop"

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "${APPS_DIR}" >/dev/null 2>&1 || true
fi
if command -v kbuildsycoca6 >/dev/null 2>&1; then
    kbuildsycoca6 --noincremental >/dev/null 2>&1 || true
elif command -v kbuildsycoca5 >/dev/null 2>&1; then
    kbuildsycoca5 --noincremental >/dev/null 2>&1 || true
fi

echo "Installed desktop launcher: ${APPS_DIR}/${APP_ID}.desktop"
echo "Installed PNG icon: ${ICON_DEST}"
echo "Installed SVG icon: ${ICON_SVG_DIR}/${APP_ID}.svg"
