"""Safe output paths for Teams export."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import uuid
from dataclasses import dataclass
from pathlib import Path

from mono365.teams.export.constants import TEMP_JSONL_SUBDIR, WINDOWS_RESERVED_NAMES
from mono365.teams.export.errors import TeamsExportPathError, TeamsExportStagingError
from mono365.teams.export.models import FrozenExportWindow, VerifiedExportUser

_UNSAFE_SEGMENT = re.compile(r"[^\w.\-@]+", re.ASCII)
_UPN_TRIM = re.compile(r"[^\w.\-@]+", re.ASCII)


def safe_chat_transcript_filename(chat_id: str) -> str:
    digest = hashlib.sha256(chat_id.encode("utf-8")).hexdigest()
    name = f"chat_{digest}.html"
    stem = name.split(".", 1)[0].upper()
    if stem in WINDOWS_RESERVED_NAMES:
        name = f"_{name}"
    return name


def resolve_under_root(root: Path, *parts: str) -> Path:
    candidate = root.joinpath(*parts).resolve()
    root_resolved = root.resolve()
    if root_resolved not in candidate.parents and candidate != root_resolved:
        raise TeamsExportPathError("Export path escapes output root.")
    return candidate


def build_export_directory_name(user: VerifiedExportUser, window: FrozenExportWindow) -> str:
    upn_part = _UPN_TRIM.sub("_", user.user_principal_name.strip())[:64] or "user"
    scope = _scope_label(window)
    stamp = window.frozen_at_utc.strftime("%Y%m%dT%H%M%SZ")
    return f"{upn_part}_{scope}_{stamp}"


def prepare_staging_workspace(exports_parent: Path, *, final_name: str) -> Path:
    exports_parent = exports_parent.resolve()
    exports_parent.mkdir(parents=True, exist_ok=True)
    final_path = exports_parent / final_name
    if final_path.exists():
        raise TeamsExportPathError(
            "An export with this name already exists. Choose a different output folder."
        )
    staging = exports_parent / f".staging-{uuid.uuid4().hex}"
    staging.mkdir(parents=True, exist_ok=False)
    apply_restrictive_permissions(staging)
    return staging


def temp_jsonl_dir(staging: Path) -> Path:
    path = resolve_under_root(staging, TEMP_JSONL_SUBDIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def remove_temp_jsonl(staging: Path) -> None:
    target = staging / TEMP_JSONL_SUBDIR
    if target.is_dir():
        shutil.rmtree(target, ignore_errors=True)


def finalize_staging_dir(staging: Path, exports_parent: Path, *, final_name: str) -> Path:
    exports_parent = exports_parent.resolve()
    destination = exports_parent / final_name
    if destination.exists():
        raise TeamsExportPathError("Export destination already exists.")
    try:
        staging.rename(destination)
    except OSError as error:
        raise TeamsExportPathError(
            "Could not move staging export directory into place."
        ) from error
    apply_restrictive_permissions(destination)
    marker = destination / ".export-complete"
    try:
        marker.write_text("complete\n", encoding="utf-8")
    except OSError as error:
        raise TeamsExportPathError(
            "Export files were published but the completion marker could not be written. "
            f"Residual sensitive directory: {destination}"
        ) from error
    return destination


def apply_restrictive_permissions(path: Path) -> None:
    """POSIX: owner-only. Windows: rely on process ACL; no elevation in Milestone A."""

    if os.name == "nt":
        return
    try:
        mode = stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR
        os.chmod(path, mode)
    except OSError as error:
        raise TeamsExportPathError(
            f"Could not apply restrictive permissions to {path}."
        ) from error


def mark_staging_cancelled(staging: Path) -> None:
    if staging.exists():
        (staging / ".export-cancelled").write_text("cancelled\n", encoding="utf-8")
        apply_restrictive_permissions(staging)


def mark_staging_failed(staging: Path) -> None:
    if staging.exists():
        (staging / ".export-failed").write_text(
            "Export did not complete.\n",
            encoding="utf-8",
        )
        apply_restrictive_permissions(staging)


@dataclass(frozen=True, slots=True)
class StagingCleanupResult:
    residual_paths: tuple[str, ...]


def destroy_staging_dir(staging: Path) -> StagingCleanupResult:
    """Remove staging workspace; return residual sensitive paths if cleanup fails."""

    if not staging.exists():
        return StagingCleanupResult(residual_paths=())
    residual: list[str] = []

    def _on_error(_func: object, path: str, _exc: object) -> None:
        residual.append(path)

    shutil.rmtree(staging, onerror=_on_error)
    if staging.exists():
        residual.append(str(staging.resolve()))
    return StagingCleanupResult(residual_paths=tuple(dict.fromkeys(residual)))


def raise_if_staging_residual(
    result: StagingCleanupResult,
    *,
    prior_error: Exception | None = None,
) -> None:
    if not result.residual_paths:
        return
    directory = str(Path(result.residual_paths[0]).parent)
    detail = (
        "Sensitive export staging files could not be fully removed. "
        f"Residual files: {', '.join(result.residual_paths)} "
        f"(directory: {directory})."
    )
    if prior_error is not None:
        raise TeamsExportStagingError(
            f"{prior_error}. {detail}",
            residual_paths=result.residual_paths,
        ) from prior_error
    raise TeamsExportStagingError(detail, residual_paths=result.residual_paths)


def _scope_label(window: FrozenExportWindow) -> str:
    if window.created_start_utc is None and window.created_end_exclusive_utc is None:
        return "all"
    if window.created_start_utc and window.created_end_exclusive_utc:
        days = (window.created_end_exclusive_utc - window.created_start_utc).days
        if days in {7, 15, 30, 90, 180, 365}:
            return f"last{days}d"
        return "range"
    return "window"