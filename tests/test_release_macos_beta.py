"""Release helper checks for scripts/release_macos_beta.sh."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "release_macos_beta.sh"


def _run_verify(dmg: Path, sha_file: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "bash",
            "-c",
            (
                f'source "{SCRIPT}" && '
                f'verify_dmg_sha256_checksum "{dmg}" "{sha_file}"'
            ),
        ],
        text=True,
        capture_output=True,
        cwd=REPO_ROOT,
    )


def test_release_script_declares_notes_file_and_prerelease() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    assert '--notes-file "$NOTES_FILE"' in text
    assert "docs/release/v0.27.0-rc.3-CHANGELOG.md" in text
    assert "--prerelease" in text
    assert 'Type YES to create GitHub prerelease' in text
    assert "verify_dmg_sha256_checksum" in text


def test_verify_dmg_sha256_accepts_matching_checksums(tmp_path: Path) -> None:
    dmg = tmp_path / "Mono365-0.27.0-rc.3-macOS-arm64.dmg"
    payload = b"rc3-checksum-test-payload"
    dmg.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    sha_file = tmp_path / "SHA256SUMS.txt"
    sha_file.write_text(f"{digest}  {dmg.name}\n", encoding="utf-8")
    result = _run_verify(dmg, sha_file)
    assert result.returncode == 0, result.stderr


def test_verify_dmg_sha256_rejects_missing_filename(tmp_path: Path) -> None:
    dmg = tmp_path / "Mono365-0.27.0-rc.3-macOS-arm64.dmg"
    dmg.write_bytes(b"x")
    sha_file = tmp_path / "SHA256SUMS.txt"
    sha_file.write_text("00" * 32 + "  other.dmg\n", encoding="utf-8")
    result = _run_verify(dmg, sha_file)
    assert result.returncode != 0
    assert "no entry" in result.stderr


def test_verify_dmg_sha256_rejects_hash_mismatch(tmp_path: Path) -> None:
    dmg = tmp_path / "Mono365-0.27.0-rc.3-macOS-arm64.dmg"
    dmg.write_bytes(b"actual-bytes")
    sha_file = tmp_path / "SHA256SUMS.txt"
    sha_file.write_text(f"{'ab' * 32}  {dmg.name}\n", encoding="utf-8")
    result = _run_verify(dmg, sha_file)
    assert result.returncode != 0
    assert "mismatch" in result.stderr


@pytest.mark.skipif(
    not (REPO_ROOT / "dist" / "release" / "Mono365-0.27.0-rc.3-macOS-arm64.dmg").is_file(),
    reason="Local RC3 DMG not built",
)
def test_local_rc3_dmg_matches_sha256sums() -> None:
    dmg = REPO_ROOT / "dist" / "release" / "Mono365-0.27.0-rc.3-macOS-arm64.dmg"
    sha = REPO_ROOT / "dist" / "release" / "SHA256SUMS.txt"
    result = _run_verify(dmg, sha)
    assert result.returncode == 0, result.stderr
