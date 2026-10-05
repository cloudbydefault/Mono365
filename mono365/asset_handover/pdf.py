"""Professional Asset Handover PDF via Qt QPdfWriter (no extra dependency)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path

from PyQt6.QtCore import QMarginsF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QFont,
    QImage,
    QPageLayout,
    QPageSize,
    QPainter,
    QPdfWriter,
    QPen,
)

from mono365.asset_handover.models import ACCESSORY, DEVICE, HandoverEvent, MANUAL, RETURN, SUPPLY

INK = QColor("#1B2430")
MUTED = QColor("#5B6775")
LINE = QColor("#D5DCE3")
HEADER = QColor("#0F3D5E")
HEADER_TEXT = QColor("#FFFFFF")
BAND = QColor("#F3F6F8")


def write_handover_pdf(
    path: Path,
    event: HandoverEvent,
    *,
    user_signature: QImage | None = None,
    it_signature: QImage | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = QPdfWriter(str(path))
    writer.setTitle(f"Mono365 Asset Handover {event.event_id}")
    writer.setCreator("Mono365")
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(16, 14, 16, 16), QPageLayout.Unit.Millimeter)
    writer.setResolution(72)
    painter = QPainter(writer)
    try:
        _render(painter, writer, event, user_signature, it_signature)
    finally:
        painter.end()


def _render(
    painter: QPainter,
    writer: QPdfWriter,
    event: HandoverEvent,
    user_signature: QImage | None,
    it_signature: QImage | None,
) -> None:
    page = writer.pageLayout().paintRectPixels(writer.resolution())
    width = page.width()
    y = 0.0
    y = _header(painter, width, y, event)
    y = _kv_section(
        painter,
        width,
        y,
        "Employee",
        (
            ("Name", event.employee_display_name),
            ("UPN", event.employee_upn or "—"),
            ("Department", event.department or "—"),
            ("Company", event.company or "—"),
        ),
    )
    devices = [item for item in event.items if item.item_kind in {DEVICE, MANUAL}]
    accessories = [item for item in event.items if item.item_kind == ACCESSORY]
    y = _table(
        painter,
        writer,
        width,
        y,
        "Assets",
        ("Type", "Device / item", "Serial / asset tag", "Manufacturer / model", "Action"),
        [
            (
                _kind_label(item.item_kind),
                item.display_name,
                item.serial or item.asset_identifier or "—",
                _manufacturer_model(item),
                "Supply" if event.event_type == SUPPLY else "Return",
            )
            for item in devices
        ]
        or (("—", "None recorded", "—", "—", "—"),),
    )
    y = _table(
        painter,
        writer,
        width,
        y,
        "Accessories",
        ("Qty", "Item", "Note", "", ""),
        [
            (
                str(item.quantity),
                item.display_name,
                item.condition_note or "—",
                "",
                "",
            )
            for item in accessories
        ]
        or (("—", "None recorded", "—", "", ""),),
    )
    y = _paragraph(painter, width, y, "Comments", event.comments or "None")
    y = _signatures(painter, width, y, event, user_signature, it_signature)
    _trace(painter, width, y, event)


def _header(painter: QPainter, width: float, y: float, event: HandoverEvent) -> float:
    band = QRectF(0, y, width, 78)
    painter.fillRect(band, HEADER)
    painter.setPen(HEADER_TEXT)
    painter.setFont(_font(16, bold=True))
    painter.drawText(
        QRectF(16, y + 10, width - 32, 24),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        "Mono365 Asset Handover",
    )
    painter.setFont(_font(11, bold=True))
    mode = "Equipment Supply" if event.event_type == SUPPLY else "Equipment Return"
    painter.drawText(
        QRectF(16, y + 34, width - 32, 18),
        Qt.AlignmentFlag.AlignLeft,
        f"Mode: {mode}",
    )
    painter.setFont(_font(9))
    painter.drawText(
        QRectF(16, y + 52, width - 32, 18),
        Qt.AlignmentFlag.AlignLeft,
        f"Record ID  {short_id(event.event_id)}    "
        f"{_display_when(event.created_at)}"
        + (f"    Tenant  {event.tenant_id}" if event.tenant_id else ""),
    )
    return y + 90


def _kv_section(
    painter: QPainter,
    width: float,
    y: float,
    title: str,
    rows: Sequence[tuple[str, str]],
) -> float:
    y = _section_title(painter, width, y, title)
    painter.setFont(_font(9))
    for label, value in rows:
        painter.setPen(MUTED)
        painter.drawText(QRectF(16, y, 110, 16), Qt.AlignmentFlag.AlignLeft, label)
        painter.setPen(INK)
        painter.drawText(
            QRectF(130, y, width - 150, 16),
            Qt.AlignmentFlag.AlignLeft,
            value,
        )
        y += 18
    return y + 8


def _table(
    painter: QPainter,
    writer: QPdfWriter,
    width: float,
    y: float,
    title: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
) -> float:
    y = _section_title(painter, width, y, title)
    col_weights = [0.14, 0.28, 0.22, 0.22, 0.14]
    usable = width - 32
    xs = [16.0]
    for weight in col_weights[:-1]:
        xs.append(xs[-1] + usable * weight)
    header_h = 20
    painter.fillRect(QRectF(16, y, usable, header_h), BAND)
    painter.setPen(QPen(LINE))
    painter.drawRect(QRectF(16, y, usable, header_h))
    painter.setPen(INK)
    painter.setFont(_font(8, bold=True))
    for index, header in enumerate(headers):
        if not header:
            continue
        right = xs[index + 1] if index + 1 < len(xs) else 16 + usable
        painter.drawText(
            QRectF(xs[index] + 4, y, right - xs[index] - 8, header_h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            header,
        )
    y += header_h
    painter.setFont(_font(8))
    for row in rows:
        row_h = 22
        if y + row_h > writer.pageLayout().paintRectPixels(writer.resolution()).height() - 80:
            writer.newPage()
            y = 0
        painter.setPen(QPen(LINE))
        painter.drawRect(QRectF(16, y, usable, row_h))
        painter.setPen(INK)
        for index, cell in enumerate(row):
            if index >= len(xs):
                break
            right = xs[index + 1] if index + 1 < len(xs) else 16 + usable
            painter.drawText(
                QRectF(xs[index] + 4, y, right - xs[index] - 8, row_h),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                cell,
            )
        y += row_h
    return y + 12


def _paragraph(painter: QPainter, width: float, y: float, title: str, body: str) -> float:
    y = _section_title(painter, width, y, title)
    painter.setPen(INK)
    painter.setFont(_font(9))
    rect = QRectF(16, y, width - 32, 64)
    painter.drawText(rect, Qt.TextFlag.TextWordWrap, body)
    return y + 72


def _signatures(
    painter: QPainter,
    width: float,
    y: float,
    event: HandoverEvent,
    user_signature: QImage | None,
    it_signature: QImage | None,
) -> float:
    y = _section_title(painter, width, y, "Signatures")
    box_w = (width - 48) / 2
    _signature_box(
        painter,
        QRectF(16, y, box_w, 110),
        "User",
        event.employee_display_name,
        user_signature,
    )
    _signature_box(
        painter,
        QRectF(32 + box_w, y, box_w, 110),
        "IT technician",
        event.operator_display_name or event.operator_upn or "IT",
        it_signature,
    )
    return y + 124


def _signature_box(
    painter: QPainter,
    rect: QRectF,
    role: str,
    caption: str,
    image: QImage | None,
) -> None:
    painter.setPen(QPen(LINE))
    painter.setBrush(QColor("#FFFFFF"))
    painter.drawRect(rect)
    painter.setPen(MUTED)
    painter.setFont(_font(8, bold=True))
    painter.drawText(
        QRectF(rect.x() + 8, rect.y() + 4, rect.width() - 16, 14),
        Qt.AlignmentFlag.AlignLeft,
        role,
    )
    if image is not None and not image.isNull():
        target = QRectF(rect.x() + 8, rect.y() + 20, rect.width() - 16, 70)
        scaled = image.scaled(
            int(target.width()),
            int(target.height()),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        painter.drawImage(target.topLeft(), scaled)
    painter.setPen(INK)
    painter.setFont(_font(8))
    painter.drawText(
        QRectF(rect.x() + 8, rect.bottom() - 18, rect.width() - 16, 14),
        Qt.AlignmentFlag.AlignLeft,
        caption,
    )


def _trace(painter: QPainter, width: float, y: float, event: HandoverEvent) -> None:
    painter.setPen(MUTED)
    painter.setFont(_font(8))
    painter.drawText(
        QRectF(16, y, width - 32, 32),
        Qt.TextFlag.TextWordWrap,
        f"Trace  Record ID {event.event_id}    "
        f"Operation {event.event_type}    "
        "Local custody evidence — not a tenant mutation.",
    )


def _section_title(painter: QPainter, width: float, y: float, title: str) -> float:
    painter.setPen(HEADER)
    painter.setFont(_font(11, bold=True))
    painter.drawText(QRectF(16, y, width - 32, 18), Qt.AlignmentFlag.AlignLeft, title)
    painter.setPen(QPen(LINE, 1))
    painter.drawLine(int(16), int(y + 20), int(width - 16), int(y + 20))
    return y + 28


def _font(size: int, *, bold: bool = False) -> QFont:
    font = QFont("Helvetica")
    font.setPointSize(size)
    font.setBold(bold)
    return font


def _kind_label(kind: str) -> str:
    if kind == DEVICE:
        return "Device"
    if kind == MANUAL:
        return "Manual"
    if kind == ACCESSORY:
        return "Accessory"
    return kind


def _manufacturer_model(item) -> str:
    parts = [part for part in (item.manufacturer, item.model) if part]
    return " / ".join(parts) if parts else "—"


def _display_when(created_at: str) -> str:
    try:
        parsed = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return created_at


def short_id(event_id: str) -> str:
    return event_id.replace("-", "")[:8]
