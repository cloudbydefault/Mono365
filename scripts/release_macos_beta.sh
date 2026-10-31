#!/usr/bin/env bash
# Validate macOS beta artifacts and print (or optionally create) the GitHub prerelease.
# Does not publish unless --publish is passed and the operator types YES.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# Verify dist/release/SHA256SUMS.txt matches the on-disk DMG (fail closed).
verify_dmg_sha256_checksum() {
  local dmg_path=$1
  local sha_file=$2
  if [[ ! -f "$dmg_path" ]]; then
    echo "Missing DMG: $dmg_path" >&2
    return 1
  fi
  if [[ ! -f "$sha_file" ]]; then
    echo "Missing SHA file: $sha_file" >&2
    return 1
  fi
  local dmg_name
  dmg_name="$(basename "$dmg_path")"
  local actual_hash
  actual_hash="$(shasum -a 256 "$dmg_path" | awk '{print $1}')"
  local matching_lines
  matching_lines="$(grep -F "$dmg_name" "$sha_file" || true)"
  if [[ -z "$matching_lines" ]]; then
    echo "SHA256SUMS.txt has no entry for ${dmg_name}." >&2
    return 1
  fi
  local line_count
  line_count="$(printf '%s\n' "$matching_lines" | sed '/^$/d' | wc -l | tr -d ' ')"
  if [[ "$line_count" != "1" ]]; then
    echo "SHA256SUMS.txt must contain exactly one entry for ${dmg_name}." >&2
    return 1
  fi
  local recorded_hash
  recorded_hash="$(printf '%s\n' "$matching_lines" | awk '{print $1}')"
  if [[ "$recorded_hash" != "$actual_hash" ]]; then
    echo "DMG SHA-256 mismatch for ${dmg_name}." >&2
    echo "  recorded: $recorded_hash" >&2
    echo "  actual:   $actual_hash" >&2
    return 1
  fi
  return 0
}

main() {
  local PUBLISH=0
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

  local PYTHON="${ROOT}/.venv/bin/python"
  if [[ ! -x "$PYTHON" ]]; then
    PYTHON="$(command -v python3)"
  fi

  local VERSION
  VERSION="$("$PYTHON" -c 'from mono365 import __version__; print(__version__)')"
  local EXPECTED="0.27.0-rc.3"
  if [[ "$VERSION" != "$EXPECTED" ]]; then
    echo "Expected version ${EXPECTED}, found ${VERSION}." >&2
    exit 1
  fi

  local COMMIT ARCH TAG DMG SHA NOTES_FILE
  COMMIT="$(git rev-parse HEAD)"
  ARCH="$(uname -m)"
  TAG="v${VERSION}"
  DMG="dist/release/Mono365-${VERSION}-macOS-${ARCH}.dmg"
  SHA="dist/release/SHA256SUMS.txt"
  NOTES_FILE="docs/release/v0.27.0-rc.3-CHANGELOG.md"

  if [[ ! -f "$DMG" ]]; then
    echo "Missing DMG: $DMG" >&2
    echo "Run scripts/build_macos.sh first." >&2
    exit 1
  fi
  if [[ ! -f "$SHA" ]]; then
    echo "Missing SHA file: $SHA" >&2
    exit 1
  fi
  if [[ ! -f "$NOTES_FILE" ]]; then
    echo "Missing release notes: $NOTES_FILE" >&2
    exit 1
  fi

  if ! verify_dmg_sha256_checksum "$DMG" "$SHA"; then
    echo "Refusing to continue until the DMG matches SHA256SUMS.txt." >&2
    exit 1
  fi

  local CMD=(
    gh release create "$TAG"
    "$DMG"
    "$SHA"
    --title "Mono365 v0.27.0 Release Candidate 3"
    --notes-file "$NOTES_FILE"
    --prerelease
    --target "$COMMIT"
  )

  echo "Validated:"
  echo "  commit:  $COMMIT"
  echo "  version: $VERSION"
  echo "  dmg:     $DMG"
  echo "  sha:     $SHA (matches DMG)"
  echo "  notes:   $NOTES_FILE"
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
}

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
  main "$@"
fi
