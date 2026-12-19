#!/usr/bin/env bash
# Build the Linux AppImage. Run from the repo root: bash packaging/build_appimage.sh
#
# flet_desktop MUST be collected (and its client tarball bundled at build
# time) or the frozen app tries to pip-install/download at runtime and dies
# before a window opens. See packaging/build_windows.py for the full story.
set -euo pipefail
cd "$(dirname "$0")/.."
BUILD_DIST="${CUBEON_BUILD_DIST:-$PWD/dist}"
BUILD_WORK="${CUBEON_BUILD_WORK:-$PWD/build/linux}"
mkdir -p "$BUILD_DIST" "$BUILD_WORK"
APPIMAGE_NAME="$(python tools/release_version.py asset linux)"
APP_VERSION="$(python tools/release_version.py current)"
export PYINSTALLER_CONFIG_DIR="$BUILD_WORK/cache"
RUNTIME_ASSETS="$(python packaging/runtime_assets.py)"
trap 'rm -rf "$RUNTIME_ASSETS"' EXIT
PYINSTALLER_EXCLUDE_ARGS="$(python packaging/runtime_assets.py --pyinstaller-excludes)"
read -r -a PYINSTALLER_EXCLUDES <<< "$PYINSTALLER_EXCLUDE_ARGS"

FLET_VERSION="$(python -c 'import flet_desktop.version; print(flet_desktop.version.version)')"
CLIENT_TAR="$(python -c 'import flet_desktop; print(flet_desktop.get_artifact_filename())')"
APP_DIR="$(python -c 'import flet_desktop, os; print(os.path.join(os.path.dirname(flet_desktop.__file__), "app"))')"
mkdir -p "$APP_DIR"
if [ ! -s "$APP_DIR/$CLIENT_TAR" ]; then
  echo "+ downloading flet client $CLIENT_TAR"
  curl -fL "https://github.com/flet-dev/flet/releases/download/v${FLET_VERSION}/${CLIENT_TAR}" \
    -o "$APP_DIR/$CLIENT_TAR"
fi
echo "+ bundled flet client: $APP_DIR/$CLIENT_TAR"

# flet-desktop scans the top level of build/linux for a launchable client.
WHEEL_LIBRARY="$BUILD_WORK/native/libcubeon-wheel.so"
python -m cubeon.desktop_scroll "$WHEEL_LIBRARY"

python -m PyInstaller --noconfirm --clean --onedir --name Cubeon \
  --distpath "$BUILD_DIST" --workpath "$BUILD_WORK/work" --specpath "$BUILD_WORK" \
  --add-data "$RUNTIME_ASSETS:assets" \
  --add-data "$APP_DIR/$CLIENT_TAR:flet_desktop/app" \
  --add-data "$PWD/packaging/install_linux.sh:setup" \
  "${PYINSTALLER_EXCLUDES[@]}" \
  --collect-data flet \
  --collect-submodules flet \
  --collect-binaries flet \
  --collect-data minecraft_launcher_lib \
  --collect-submodules minecraft_launcher_lib \
  --collect-binaries minecraft_launcher_lib \
  --collect-submodules flet_desktop \
  --collect-submodules cubeon.lang \
  --hidden-import cubeon.backup \
  --hidden-import cubeon.gate \
  --hidden-import cubeon.invites \
  --hidden-import cubeon.jre \
  --hidden-import cubeon.minekube \
  --collect-submodules templates \
  "$PWD/main.py"
# NOTE: no --add-data for templates/ - the palettes ship as bytecode via
# --collect-submodules only, so the artifact contains no readable .py source.

APPDIR="$BUILD_DIST/AppDir"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
mv "$BUILD_DIST/Cubeon/"* "$APPDIR/usr/bin/"
rmdir "$BUILD_DIST/Cubeon"
# Install after freezing so only the helper ships, using the host GTK stack.
mkdir -p "$APPDIR/usr/bin/_internal/native"
cp "$WHEEL_LIBRARY" "$APPDIR/usr/bin/_internal/native/"
cp assets/icon_256.png "$APPDIR/usr/share/icons/hicolor/256x256/apps/cubeon.png"
cp assets/icon_256.png "$APPDIR/cubeon.png"
cat > "$APPDIR/cubeon.desktop" <<'EOF'
[Desktop Entry]
Name=Cubeon
Exec=AppRun
Icon=cubeon
Type=Application
Categories=Game;
Comment=Minecraft launcher with a friends layer
EOF
cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/bash
HERE="$(dirname "$(readlink -f "$0")")"
export CUBEON_APPIMAGE_PATH="${APPIMAGE:-${CUBEON_APPIMAGE_PATH:-}}"
exec "$HERE/usr/bin/Cubeon" "$@"
EOF
chmod +x "$APPDIR/AppRun"
python tools/check_linux_runtime.py "$APPDIR/usr/bin/Cubeon"
mkdir -p dist
if [ -x dist/appimagetool ] || curl -sL -o dist/appimagetool https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage; then
  chmod +x dist/appimagetool
  # Absolute paths: appimagetool re-executes itself from a temp mount when run
  # with APPIMAGE_EXTRACT_AND_RUN=1 (no FUSE), and the continuous build then
  # fails to resolve a RELATIVE AppDir ("no such file or directory: dist/AppDir")
  # even though it exists. $PWD is absolute, so this works either way.
  APPIMAGE_EXTRACT_AND_RUN=1 dist/appimagetool "$APPDIR" "$BUILD_DIST/$APPIMAGE_NAME"
  echo "Built $BUILD_DIST/$APPIMAGE_NAME"
else
  tar -czf "$BUILD_DIST/Cubeon-${APP_VERSION}-Linux-x86_64.tar.gz" -C "$BUILD_DIST" AppDir
  echo "Built $BUILD_DIST/Cubeon-${APP_VERSION}-Linux-x86_64.tar.gz"
fi
