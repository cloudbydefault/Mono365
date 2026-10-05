"""Local technician signature persistence (never auto-reuse end-user signatures)."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtGui import QImage


TECHNICIAN_SIGNATURE_FILENAME = "technician_signature.png"


def technician_signature_path(handover_dir: Path) -> Path:
    return handover_dir / TECHNICIAN_SIGNATURE_FILENAME


def save_technician_signature(handover_dir: Path, image: QImage) -> Path:
    handover_dir.mkdir(parents=True, exist_ok=True)
    path = technician_signature_path(handover_dir)
    if image.isNull() or not image.save(str(path), "PNG"):
        raise RuntimeError("The IT signature could not be saved locally.")
    return path


def load_technician_signature(handover_dir: Path) -> QImage | None:
    path = technician_signature_path(handover_dir)
    if not path.exists():
        return None
    image = QImage(str(path))
    if image.isNull():
        return None
    return image
