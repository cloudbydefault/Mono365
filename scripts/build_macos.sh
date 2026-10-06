#!/usr/bin/env bash
# Build an ad-hoc-signed Mono365 macOS .app and DMG for private beta.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ ! -f "run.py" || ! -d "mono365" || ! -f "packaging/Mono365.spec" ]]; then
  echo "Build must run from the Mono365 repository root (resolved: $ROOT)." >&2
  exit 1
fi

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "macOS packaging requires Darwin." >&2
  exit 1
fi

ARCH="$(uname -m)"
PYTHON="${ROOT}/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
  python3 -m venv "${ROOT}/.venv"
  PYTHON="${ROOT}/.venv/bin/python"
fi

"$PYTHON" -m pip install --upgrade pip
"$PYTHON" -m pip install -r requirements-dev.txt

VERSION="$("$PYTHON" -c 'from mono365 import __version__; print(__version__)')"
APP="${ROOT}/dist/Mono365.app"
STAGE="${ROOT}/dist/dmg-stage"
RELEASE_DIR="${ROOT}/dist/release"
DMG_NAME="Mono365-${VERSION}-macOS-${ARCH}.dmg"
DMG_PATH="${RELEASE_DIR}/${DMG_NAME}"
SMOKE_JSON="${RELEASE_DIR}/packaging-smoke.json"
CODESIGN_LOG="${RELEASE_DIR}/codesign.txt"
SPCTL_LOG="${RELEASE_DIR}/spctl.txt"

# Clean only Mono365 packaging outputs.
rm -rf \
  "${ROOT}/build/Mono365" \
  "${ROOT}/build/Mono365.spec" \
  "${ROOT}/dist/Mono365" \
  "${APP}" \
  "${STAGE}"
mkdir -p "${RELEASE_DIR}"
rm -f "${DMG_PATH}" "${RELEASE_DIR}/SHA256SUMS.txt" "${SMOKE_JSON}" "${CODESIGN_LOG}" "${SPCTL_LOG}"

"$PYTHON" -m PyInstaller --noconfirm --clean --distpath "${ROOT}/dist" --workpath "${ROOT}/build" \
  "${ROOT}/packaging/Mono365.spec"

if [[ ! -d "$APP" ]]; then
  echo "Expected app bundle was not produced: $APP" >&2
  exit 1
fi

EXECUTABLE="${APP}/Contents/MacOS/Mono365"
if [[ ! -x "$EXECUTABLE" ]]; then
  echo "Bundle executable is missing or not executable: $EXECUTABLE" >&2
  exit 1
fi

codesign --force --deep --sign - "$APP"
{
  echo "=== codesign -dv --verbose=4 ==="
  codesign -dv --verbose=4 "$APP" 2>&1 || true
  echo
  echo "=== codesign --verify --deep --strict --verbose=2 ==="
  codesign --verify --deep --strict --verbose=2 "$APP"
} | tee "$CODESIGN_LOG"

{
  echo "=== spctl --assess --type execute --verbose=4 ==="
  if ! spctl --assess --type execute --verbose=4 "$APP"; then
    echo "spctl rejected the ad-hoc, unnotarized beta (expected for this release)."
  fi
} >"$SPCTL_LOG" 2>&1 || true
cat "$SPCTL_LOG"

# Packaged-app smoke test (no event loop hang).
MONO365_PACKAGING_SMOKE=1 MONO365_SMOKE_RESULT="${SMOKE_JSON}" "$EXECUTABLE"
if [[ ! -f "$SMOKE_JSON" ]]; then
  echo "Packaging smoke test did not write ${SMOKE_JSON}" >&2
  exit 1
fi
"$PYTHON" - <<'PY'
import json, sys
from pathlib import Path
payload = json.loads(Path("dist/release/packaging-smoke.json").read_text(encoding="utf-8"))
resources = payload["resources"]
assert payload["version"] == __import__("mono365").__version__
assert payload["icon_configured"]
assert payload["settings_visible"]
assert resources["bootstrap_exists"], resources
assert resources["worker_exists"], resources
assert resources["png_exists"], resources
print("Packaging smoke test passed.")
PY

# Launch the real bundle for visual confirmation; best-effort and non-blocking.
open "$APP" || true

rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/Mono365.app"
ln -s /Applications "$STAGE/Applications"

hdiutil create \
  -volname "Mono365" \
  -srcfolder "$STAGE" \
  -ov \
  -format UDZO \
  "$DMG_PATH"

(
  cd "$RELEASE_DIR"
  shasum -a 256 "$DMG_NAME" > SHA256SUMS.txt
)

echo
echo "App bundle: $APP"
echo "DMG: $DMG_PATH"
echo "SHA-256:"
cat "${RELEASE_DIR}/SHA256SUMS.txt"
echo "Size: $(du -h "$DMG_PATH" | awk '{print $1}')"
