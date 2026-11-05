"""Resizable table columns with persisted layout and header reset menu."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from PyQt6.QtCore import QByteArray, QSettings, QTimer, Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QMenu,
    QTableView,
    QTableWidget,
    QWidget,
)

from mono365.core.paths import get_app_paths

_LAYOUT_VERSION = 1
_SETTINGS_GROUP = "tables"


class ColumnResizeKind(str, Enum):
    INTERACTIVE = "interactive"
    FIXED = "fixed"
    FIT_CONTENT = "fit_content"


@dataclass(frozen=True, slots=True)
class TableColumnSpec:
    kind: ColumnResizeKind = ColumnResizeKind.INTERACTIVE
    default_width: int = 120
    minimum_width: int = 48


def uniform_data_columns(
    count: int,
    *,
    default_width: int = 120,
    minimum_width: int = 48,
) -> tuple[TableColumnSpec, ...]:
    spec = TableColumnSpec(
        default_width=default_width,
        minimum_width=minimum_width,
    )
    return tuple(spec for _ in range(count))


def checkbox_column(*, width: int = 40) -> TableColumnSpec:
    return TableColumnSpec(
        kind=ColumnResizeKind.FIXED,
        default_width=width,
        minimum_width=width,
    )


class _TableLike(Protocol):
    def horizontalHeader(self) -> QHeaderView: ...
    def columnCount(self) -> int: ...
    def setHorizontalScrollMode(self, mode) -> None: ...


_layout_settings: QSettings | None = None


def get_table_layout_settings() -> QSettings:
    global _layout_settings
    if _layout_settings is None:
        config_dir = get_app_paths().config
        config_dir.mkdir(parents=True, exist_ok=True)
        ini_path = config_dir / "table_columns.ini"
        _layout_settings = QSettings(str(ini_path), QSettings.Format.IniFormat)
    return _layout_settings


def reset_table_layout_settings_cache() -> None:
    global _layout_settings
    _layout_settings = None


@dataclass(slots=True)
class TableColumnLayoutHandle:
    settings_key: str
    schema_id: str
    _header: QHeaderView
    _columns: tuple[TableColumnSpec, ...]
    _settings: QSettings
    _save_timer: QTimer

    def reset_to_defaults(self) -> None:
        _apply_default_widths(self._header, self._columns)
        _persist_header_state(
            self._settings,
            self.settings_key,
            self._header,
            column_count=len(self._columns),
            schema_id=self.schema_id,
        )

    def save_now(self) -> None:
        _persist_header_state(
            self._settings,
            self.settings_key,
            self._header,
            column_count=len(self._columns),
            schema_id=self.schema_id,
        )


def _disconnect_header_layout(header: QHeaderView) -> None:
    try:
        header.customContextMenuRequested.disconnect()
    except TypeError:
        pass
    try:
        header.sectionResized.disconnect()
    except TypeError:
        pass


def reconfigure_table_column_layout(
    table: QTableWidget | QTableView,
    *,
    settings_key: str,
    columns: tuple[TableColumnSpec, ...],
    schema_id: str = "",
    settings: QSettings | None = None,
) -> TableColumnLayoutHandle:
    """Replace column layout wiring (e.g. when table schema changes)."""
    _disconnect_header_layout(table.horizontalHeader())
    return attach_table_column_layout(
        table,
        settings_key=settings_key,
        columns=columns,
        settings=settings,
        schema_id=schema_id,
    )


def attach_table_column_layout(
    table: QTableWidget | QTableView,
    *,
    settings_key: str,
    columns: tuple[TableColumnSpec, ...],
    schema_id: str = "",
    settings: QSettings | None = None,
) -> TableColumnLayoutHandle:
    """Configure interactive column resizing, persistence, and reset menu."""

    store = settings or get_table_layout_settings()
    header = table.horizontalHeader()
    if len(columns) != table.columnCount():
        raise ValueError(
            f"Column spec count ({len(columns)}) must match table columns "
            f"({table.columnCount()}) for {settings_key!r}."
        )

    table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    header.setStretchLastSection(False)
    header.setSectionsMovable(False)
    header.setMinimumSectionSize(min(spec.minimum_width for spec in columns))
    header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    _apply_column_modes(header, columns)
    restored = _try_restore_header_state(
        store,
        settings_key,
        header,
        expected_columns=len(columns),
        expected_schema_id=schema_id,
    )
    if not restored:
        _apply_default_widths(header, columns)

    save_timer = QTimer(header)
    save_timer.setSingleShot(True)
    save_timer.setInterval(250)

    def _schedule_save() -> None:
        save_timer.start()

    def _flush_save() -> None:
        _persist_header_state(
            store,
            settings_key,
            header,
            column_count=len(columns),
            schema_id=schema_id,
        )

    save_timer.timeout.connect(_flush_save)
    header.sectionResized.connect(lambda *_args: _schedule_save())

    handle = TableColumnLayoutHandle(
        settings_key=settings_key,
        schema_id=schema_id,
        _header=header,
        _columns=columns,
        _settings=store,
        _save_timer=save_timer,
    )

    def _show_header_menu(position) -> None:  # noqa: ANN001
        menu = QMenu(header)
        reset_action = QAction("Reset column widths", menu)
        reset_action.triggered.connect(handle.reset_to_defaults)
        menu.addAction(reset_action)
        menu.exec(header.mapToGlobal(position))

    header.customContextMenuRequested.connect(_show_header_menu)
    return handle


def _settings_prefix(settings_key: str) -> str:
    cleaned = settings_key.strip().replace("/", ".")
    if not cleaned:
        raise ValueError("settings_key is required.")
    return f"{_SETTINGS_GROUP}/{cleaned}"


def _apply_column_modes(header: QHeaderView, columns: tuple[TableColumnSpec, ...]) -> None:
    for index, spec in enumerate(columns):
        if spec.kind is ColumnResizeKind.FIXED:
            header.setSectionResizeMode(index, QHeaderView.ResizeMode.Fixed)
        elif spec.kind is ColumnResizeKind.FIT_CONTENT:
            header.setSectionResizeMode(index, QHeaderView.ResizeMode.Interactive)
        else:
            header.setSectionResizeMode(index, QHeaderView.ResizeMode.Interactive)


def _apply_default_widths(header: QHeaderView, columns: tuple[TableColumnSpec, ...]) -> None:
    for index, spec in enumerate(columns):
        if spec.kind is ColumnResizeKind.FIT_CONTENT:
            header.resizeSection(index, header.sectionSizeHint(index))
        else:
            header.resizeSection(index, spec.default_width)


def _try_restore_header_state(
    settings: QSettings,
    settings_key: str,
    header: QHeaderView,
    *,
    expected_columns: int,
    expected_schema_id: str = "",
) -> bool:
    prefix = _settings_prefix(settings_key)
    stored_version = settings.value(f"{prefix}/version", 0, type=int)
    stored_columns = settings.value(f"{prefix}/column_count", 0, type=int)
    stored_schema = settings.value(f"{prefix}/schema_id", "", type=str)
    if stored_version != _LAYOUT_VERSION or stored_columns != expected_columns:
        return False
    if expected_schema_id and stored_schema != expected_schema_id:
        return False
    raw = settings.value(f"{prefix}/state")
    if not isinstance(raw, (QByteArray, bytes, bytearray)) and raw is not None:
        if isinstance(raw, str):
            try:
                state = QByteArray.fromBase64(raw.encode("ascii"))
            except ValueError:
                return False
        else:
            return False
    elif isinstance(raw, str):
        state = QByteArray.fromBase64(raw.encode("ascii"))
    elif raw is None:
        return False
    else:
        state = QByteArray(raw)
    if state.isEmpty():
        return False
    return header.restoreState(state)


def _persist_header_state(
    settings: QSettings,
    settings_key: str,
    header: QHeaderView,
    *,
    column_count: int,
    schema_id: str = "",
) -> None:
    prefix = _settings_prefix(settings_key)
    state = header.saveState()
    settings.setValue(f"{prefix}/version", _LAYOUT_VERSION)
    settings.setValue(f"{prefix}/column_count", column_count)
    settings.setValue(f"{prefix}/schema_id", schema_id)
    settings.setValue(f"{prefix}/state", state.toBase64().data().decode("ascii"))
    settings.sync()
