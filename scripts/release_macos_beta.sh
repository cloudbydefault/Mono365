#!/usr/bin/env bash
# Validate macOS beta artifacts and print (or optionally create) the GitHub prerelease.
# Does not publish unless --publish is passed and the operator types YES.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PUBLISH=0
if [[ "${1:-}" == "--publish" ]]; then
  PUBLISH=1
fi

if [[ ! -f "run.py" || ! -d "mono365" ]]; then
  echo "Release helper must run from the Mono365 repository root." >&2
  exit 1
fi

if [[ -n "$(git status --porcelain)" ]]; then
  echo "Git working tree is not clean. Commit or stash changes first." >&2
  git status --short
  exit 1
fi

PYTHON="${ROOT}/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="$(command -v python3)"
fi

VERSION="$("$PYTHON" -c 'from mono365 import __version__; print(__version__)')"
EXPECTED="0.27.0-rc.2"
if [[ "$VERSION" != "$EXPECTED" ]]; then
  echo "Expected version ${EXPECTED}, found ${VERSION}." >&2
  exit 1
fi

COMMIT="$(git rev-parse HEAD)"
ARCH="$(uname -m)"
TAG="v${VERSION}"
DMG="dist/release/Mono365-${VERSION}-macOS-${ARCH}.dmg"
SHA="dist/release/SHA256SUMS.txt"

if [[ ! -f "$DMG" ]]; then
  echo "Missing DMG: $DMG" >&2
  echo "Run scripts/build_macos.sh first." >&2
  exit 1
fi
if [[ ! -f "$SHA" ]]; then
  echo "Missing SHA file: $SHA" >&2
  exit 1
fi

CMD=(
  gh release create "$TAG"
  "$DMG"
  "$SHA"
  --title "Mono365 v0.27.0 Release Candidate 2"
  --prerelease
  --target "$COMMIT"
)

echo "Validated:"
echo "  commit:  $COMMIT"
echo "  version: $VERSION"
echo "  dmg:     $DMG"
echo "  sha:     $SHA"
echo
echo "Exact GitHub prerelease command:"
printf '  %q' "${CMD[@]}"
echo
echo

if [[ "$PUBLISH" -ne 1 ]]; then
  echo "Not published. Re-run with --publish and type YES to create the prerelease."
  exit 0
fi

read -r -p "Type YES to create GitHub prerelease ${TAG}: " confirm
if [[ "$confirm" != "YES" ]]; then
  echo "Aborted; GitHub release was not created."
  exit 1
fi

"${CMD[@]}"
