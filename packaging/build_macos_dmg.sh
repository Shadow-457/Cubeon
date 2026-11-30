#!/usr/bin/env bash
# Package an existing verified .app; shared by normal builds and release repair.
set -euo pipefail
APP_BUNDLE="${1:?Pass the Cubeon.app path}"
OUTPUT="${2:?Pass the output DMG path}"
if [ "$(uname -s)" != Darwin ] || [ ! -d "$APP_BUNDLE/Contents" ]; then
  echo "DMG packaging requires macOS and a built Cubeon.app" >&2
  exit 1
fi
STAGING="$(mktemp -d "${TMPDIR:-/tmp}/cubeon-dmg.XXXXXX")"
trap 'rm -rf "$STAGING"' EXIT
ditto "$APP_BUNDLE" "$STAGING/Cubeon.app"
ln -s /Applications "$STAGING/Applications"
mkdir -p "$(dirname "$OUTPUT")"
hdiutil create -volname Cubeon -srcfolder "$STAGING" -ov -format UDZO "$OUTPUT"
# DiskImages can hold a just-created image briefly on a hosted runner.
for attempt in 1 2 3 4; do
  if verify_log="$(LC_ALL=C hdiutil verify "$OUTPUT" 2>&1)"; then
    printf '%s\n' "$verify_log"
    break
  else
    verify_status=$?
  fi
  printf '%s\n' "$verify_log" >&2
  if [[ "$verify_log" != *"Resource temporarily unavailable"* || "$attempt" -eq 4 ]]; then
    exit "$verify_status"
  fi
  sleep "$attempt"
done
echo "Built $OUTPUT"
