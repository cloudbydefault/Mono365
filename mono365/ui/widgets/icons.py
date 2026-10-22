"""Tinted SVG icon registry for Operator Console widgets."""

from __future__ import annotations

from functools import lru_cache

from PyQt6.QtCore import QByteArray, QRectF, QSize, Qt
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

from mono365.core.resources import bundled_resource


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
