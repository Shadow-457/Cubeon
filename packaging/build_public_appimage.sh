#!/usr/bin/env bash
# Public Linux build: normal launcher, Friends feature disabled.
#
# flet_desktop must be collected + client bundled (see build_windows.py).
set -e
cd "$(dirname "$0")/.."
PUBLIC_ASSETS="$(python packaging/runtime_assets.py --public)"
trap 'rm -rf "$PUBLIC_ASSETS"' EXIT
PYINSTALLER_EXCLUDE_ARGS="$(python packaging/runtime_assets.py --public --pyinstaller-excludes)"
read -r -a PYINSTALLER_EXCLUDES <<< "$PYINSTALLER_EXCLUDE_ARGS"

FLET_VERSION="$(python -c 'import flet_desktop.version; print(flet_desktop.version.version)')"
CLIENT_TAR="$(python -c 'import flet_desktop; print(flet_desktop.get_artifact_filename())')"
APP_DIR="$(python -c 'import flet_desktop, os; print(os.path.join(os.path.dirname(flet_desktop.__file__), "app"))')"
mkdir -p "$APP_DIR"
if [ ! -s "$APP_DIR/$CLIENT_TAR" ]; then
  curl -fL "https://github.com/flet-dev/flet/releases/download/v${FLET_VERSION}/${CLIENT_TAR}" \
    -o "$APP_DIR/$CLIENT_TAR"
fi
echo "+ bundled flet client: $APP_DIR/$CLIENT_TAR"

WHEEL_LIBRARY="$PWD/build/linux-public/native/libcubeon-wheel.so"
python -m cubeon.desktop_scroll "$WHEEL_LIBRARY"

python -m PyInstaller --noconfirm --clean --onedir --name Cubeon \
  --add-data "$PUBLIC_ASSETS:assets" \
  --add-data "$APP_DIR/$CLIENT_TAR:flet_desktop/app" \
  "${PYINSTALLER_EXCLUDES[@]}" \
  --collect-data flet \
  --collect-submodules flet \
  --collect-binaries flet \
  --collect-submodules flet_desktop \
  --collect-data minecraft_launcher_lib \
  --collect-submodules minecraft_launcher_lib \
  --collect-binaries minecraft_launcher_lib \
  --collect-submodules cubeon.lang \
  --hidden-import cubeon.backup \
  --hidden-import cubeon.gate \
  --hidden-import cubeon.invites \
  --hidden-import cubeon.jre \
  --hidden-import cubeon.minekube \
  --collect-submodules templates main.py
# No templates data copy: bytecode only - no raw .py source ships.

APPDIR=dist/AppDir
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
mv dist/Cubeon/* "$APPDIR/usr/bin/"; rmdir dist/Cubeon
mkdir -p "$APPDIR/usr/bin/_internal/native"
cp "$WHEEL_LIBRARY" "$APPDIR/usr/bin/_internal/native/"
cp "$PUBLIC_ASSETS/icon_256.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/cubeon-public.png"
cp "$PUBLIC_ASSETS/icon_256.png" "$APPDIR/cubeon-public.png"
cat > "$APPDIR/cubeon.desktop" <<'EOF'
[Desktop Entry]
Name=Cubeon
Exec=AppRun
Icon=cubeon-public
Type=Application
Categories=Game;
Comment=Minecraft launcher
EOF
cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/bash
HERE="$(dirname "$(readlink -f "$0")")"
export CUBEON_APPIMAGE_PATH="${APPIMAGE:-${CUBEON_APPIMAGE_PATH:-}}"
exec "$HERE/usr/bin/Cubeon" "$@"
EOF
chmod +x "$APPDIR/AppRun"
python tools/check_linux_runtime.py "$APPDIR/usr/bin/Cubeon"
if [ -x dist/appimagetool ] || curl -sL -o dist/appimagetool https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage; then
  chmod +x dist/appimagetool
  APP_VERSION="$(python tools/release_version.py current)"
  APPIMAGE_EXTRACT_AND_RUN=1 dist/appimagetool "$APPDIR" "dist/Cubeon-${APP_VERSION}-public-Linux-x86_64.AppImage"
else
  APP_VERSION="$(python tools/release_version.py current)"
  tar -czf "dist/Cubeon-${APP_VERSION}-public-Linux-x86_64.tar.gz" -C dist AppDir
fi
echo "Built public Cubeon in dist/ (Friends disabled)"
