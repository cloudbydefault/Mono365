"""Tinted SVG icon registry and Retina brand mark."""

from __future__ import annotations

from functools import lru_cache

from PyQt6.QtCore import QByteArray, QEvent, QRectF, QSize, Qt
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QLabel, QWidget

from mono365.core.resources import application_png_icon, bundled_resource

BRAND_MARK_LOGICAL_PX = 40


class IconRegistry:
    """Render vendored Phosphor SVGs to tinted QIcons."""

    def __init__(self) -> None:
        self._cache: dict[tuple[str, str, int], QIcon] = {}

    def pixmap(self, name: str, color: str, size: int = 18) -> QPixmap:
        icon = self.icon(name, color, size)
        return icon.pixmap(QSize(size, size))

    def icon(self, name: str, color: str, size: int = 18) -> QIcon:
        key = (name, color.casefold(), size)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        path = bundled_resource("mono365", "resources", "icons", "ui", f"{name}.svg")
        if not path.is_file():
            raise FileNotFoundError(f"Missing Operator Console icon: {name}")
        svg = path.read_text(encoding="utf-8").replace("currentColor", color)
        renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
        image = QPixmap(size, size)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        renderer.render(painter, QRectF(0, 0, size, size))
        painter.end()
        icon = QIcon(image)
        self._cache[key] = icon
        return icon

    def names(self) -> tuple[str, ...]:
        folder = bundled_resource("mono365", "resources", "icons", "ui")
        return tuple(sorted(path.stem for path in folder.glob("*.svg")))


@lru_cache(maxsize=1)
def icon_registry() -> IconRegistry:
    return IconRegistry()


def brand_mark_pixmap(
    logical_size: int = BRAND_MARK_LOGICAL_PX,
    *,
    device_pixel_ratio: float = 1.0,
    source: QPixmap | None = None,
) -> QPixmap:
    """Scale the official monkey artwork for the given logical size and DPR."""

    pixmap = source if source is not None else QPixmap(str(application_png_icon()))
    if pixmap.isNull():
        return pixmap
    ratio = max(1.0, float(device_pixel_ratio))
    pixel = max(1, int(round(logical_size * ratio)))
    scaled = pixmap.scaled(
        pixel,
        pixel,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    scaled.setDevicePixelRatio(ratio)
    return scaled


class BrandMark(QLabel):
    """Sidebar monkey logo that renders at the screen device-pixel ratio."""

    def __init__(
        self,
        logical_size: int = BRAND_MARK_LOGICAL_PX,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._logical = logical_size
        self._source = QPixmap(str(application_png_icon()))
        self.setFixedSize(logical_size, logical_size)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._refresh()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._refresh()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        dpr_change = getattr(QEvent.Type, "DevicePixelRatioChange", None)
        if dpr_change is not None and event.type() == dpr_change:
            self._refresh()

    def _refresh(self) -> None:
        if self._source.isNull():
            return
        self.setPixmap(
            brand_mark_pixmap(
                self._logical,
                device_pixel_ratio=self.devicePixelRatioF(),
                source=self._source,
            )
        )
