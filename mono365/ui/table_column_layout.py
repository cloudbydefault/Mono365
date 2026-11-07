"""Resizable table columns with persisted layout and header reset menu."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from PyQt6.QtCore import QByteArray, QObject, QPoint, QSettings, QTimer, Qt, pyqtSlot
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QMenu,
    QTableView,
    QTableWidget,
    QTreeWidget,
    QWidget,
)

from mono365.core.paths import get_app_paths

_LAYOUT_VERSION = 1
_SETTINGS_GROUP = "tables"
_CONTROLLER_TYPE_NAME = "_TableColumnLayoutController"
# QObject.dynamicProperty / QVariant round-trips differ across Python/Qt versions (e.g. CI 3.11).
# Keep the active controller on a plain Python attribute on the QHeaderView.
_HEADER_ACTIVE_CONTROLLER_ATTR = "_mono365_table_column_layout_controller"
_TABLE_COLUMN_LAYOUT_HANDLE_ATTR = "_mono365_table_column_layout_handle"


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


def _header_for_table(table: QTableWidget | QTableView | QTreeWidget) -> QHeaderView:
    """QTreeWidget exposes the header via ``header()``; table views use ``horizontalHeader()``."""
    if isinstance(table, QTreeWidget):
        return table.header()
    return table.horizontalHeader()


_layout_settings: QSettings | None = None


def get_table_layout_settings() -> QSettings:
    global _layout_settings
    if _layout_settings is not None:
        try:
            _layout_settings.fileName()
        except RuntimeError:
            # QApplication teardown (tests / window close) can delete the wrapped QSettings.
            _layout_settings = None
    if _layout_settings is None:
        config_dir = get_app_paths().config
        config_dir.mkdir(parents=True, exist_ok=True)
        ini_path = config_dir / "table_columns.ini"
        _layout_settings = QSettings(str(ini_path), QSettings.Format.IniFormat)
    return _layout_settings


def reset_table_layout_settings_cache() -> None:
    global _layout_settings
    _layout_settings = None


class _TableColumnLayoutController(QObject):
    """Owns debounced persistence and header signal wiring for one layout binding."""

    def __init__(
        self,
        *,
        header: QHeaderView,
        store: QSettings,
        settings_key: str,
        schema_id: str,
        columns: tuple[TableColumnSpec, ...],
        handle: TableColumnLayoutHandle | None = None,
    ) -> None:
        super().__init__(header)
        self._header = header
        self._store = store
        self._settings_key = settings_key
        self._schema_id = schema_id
        self._columns = columns
        self._handle = handle
        self._viewport = header.viewport()
        self._retired = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._flush_save)
        header.sectionResized.connect(self._on_section_resized)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._on_header_custom_context_menu)

    def retire(self, *, flush: bool = True) -> None:
        if self._retired or _sip_is_deleted(self):
            return
        try:
            self._timer.stop()
        except RuntimeError:
            pass
        if flush:
            self._flush_save()
        self._retired = True
        try:
            self._header.sectionResized.disconnect(self._on_section_resized)
        except TypeError:
            pass
        try:
            self._header.customContextMenuRequested.disconnect(self._on_header_custom_context_menu)
        except TypeError:
            pass
        if _active_layout_controller(self._header) is self:
            setattr(self._header, _HEADER_ACTIVE_CONTROLLER_ATTR, None)
        table = _table_widget_for_header(self._header)
        if table is not None:
            handle = _layout_handle_for_table(table)
            if handle is not None and handle._controller is self:
                setattr(table, _TABLE_COLUMN_LAYOUT_HANDLE_ATTR, None)
        self.deleteLater()

    def flush_now(self) -> None:
        self._timer.stop()
        self._flush_save()

    def _on_section_resized(self, *_args: object) -> None:
        if self._retired:
            return
        self._timer.start()

    def _flush_save(self) -> None:
        if self._retired:
            return
        _persist_header_state(
            self._store,
            self._settings_key,
            self._header,
            column_count=len(self._columns),
            schema_id=self._schema_id,
        )

    @pyqtSlot()
    def _apply_reset_from_menu(self) -> None:
        if self._retired or self._handle is None:
            return
        self._handle.reset_to_defaults()

    @pyqtSlot(QPoint)
    def _on_header_custom_context_menu(self, position: QPoint) -> None:
        self._show_header_menu(position)

    def _show_header_menu(self, position) -> None:  # noqa: ANN001
        if self._retired or self._handle is None:
            return
        menu = QMenu(self._header)
        reset_action = QAction("Reset column widths", menu)
        # Connect via QObject slot — PyQt6 cannot weakref a dataclass handle as signal target.
        reset_action.triggered.connect(self._apply_reset_from_menu)
        menu.addAction(reset_action)
        menu.popup(self._header.mapToGlobal(position))


@dataclass(slots=True)
class TableColumnLayoutHandle:
    settings_key: str
    schema_id: str
    _header: QHeaderView
    _columns: tuple[TableColumnSpec, ...]
    _settings: QSettings
    _controller: _TableColumnLayoutController

    def reset_to_defaults(self) -> None:
        _apply_default_widths(self._header, self._columns)
        self._controller.flush_now()

    def save_now(self) -> None:
        self._controller.flush_now()


def _table_widget_for_header(
    header: QHeaderView,
) -> QTableWidget | QTableView | QTreeWidget | None:
    parent = header.parentWidget()
    if isinstance(parent, (QTableWidget, QTableView, QTreeWidget)):
        return parent
    return None


def _layout_handle_for_table(
    table: QTableWidget | QTableView | QTreeWidget,
) -> TableColumnLayoutHandle | None:
    handle = getattr(table, _TABLE_COLUMN_LAYOUT_HANDLE_ATTR, None)
    if isinstance(handle, TableColumnLayoutHandle):
        return handle
    return None


def _sip_is_deleted(obj: QObject) -> bool:
    try:
        from PyQt6 import sip

        return sip.isdeleted(obj)
    except (ImportError, TypeError):
        return False


def _active_layout_controller(header: QHeaderView) -> _TableColumnLayoutController | None:
    table = _table_widget_for_header(header)
    if table is not None:
        handle = _layout_handle_for_table(table)
        if handle is not None:
            ctrl = handle._controller
            if (
                isinstance(ctrl, _TableColumnLayoutController)
                and not ctrl._retired
                and not _sip_is_deleted(ctrl)
            ):
                # Canonical lifetime anchor is the table handle; re-bind header wrappers.
                setattr(header, _HEADER_ACTIVE_CONTROLLER_ATTR, ctrl)
                return ctrl
            setattr(table, _TABLE_COLUMN_LAYOUT_HANDLE_ATTR, None)
    value = getattr(header, _HEADER_ACTIVE_CONTROLLER_ATTR, None)
    if isinstance(value, _TableColumnLayoutController):
        if value._retired or _sip_is_deleted(value):
            setattr(header, _HEADER_ACTIVE_CONTROLLER_ATTR, None)
            return None
        return value
    return None


def _retire_layout_controller(header: QHeaderView, *, flush: bool = True) -> None:
    controller = _active_layout_controller(header)
    if controller is not None:
        controller.retire(flush=flush)


def retire_table_column_layout(
    table: QTableWidget | QTableView | QTreeWidget,
    *,
    flush: bool = True,
) -> None:
    """Persist and detach the active layout controller before column/schema changes."""
    _retire_layout_controller(_header_for_table(table), flush=flush)


def reconfigure_table_column_layout(
    table: QTableWidget | QTableView | QTreeWidget,
    *,
    settings_key: str,
    columns: tuple[TableColumnSpec, ...],
    schema_id: str = "",
    settings: QSettings | None = None,
) -> TableColumnLayoutHandle:
    """Replace column layout wiring (e.g. when table schema changes)."""
    header = _header_for_table(table)
    _retire_layout_controller(header, flush=True)
    return attach_table_column_layout(
        table,
        settings_key=settings_key,
        columns=columns,
        settings=settings,
        schema_id=schema_id,
    )


def attach_table_column_layout(
    table: QTableWidget | QTableView | QTreeWidget,
    *,
    settings_key: str,
    columns: tuple[TableColumnSpec, ...],
    schema_id: str = "",
    settings: QSettings | None = None,
) -> TableColumnLayoutHandle:
    """Configure interactive column resizing, persistence, and reset menu."""

    store = settings or get_table_layout_settings()
    header = _header_for_table(table)
    if len(columns) != table.columnCount():
        raise ValueError(
            f"Column spec count ({len(columns)}) must match table columns "
            f"({table.columnCount()}) for {settings_key!r}."
        )

    _retire_layout_controller(header, flush=True)

    table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    header.setStretchLastSection(False)
    header.setSectionsMovable(False)
    header.setMinimumSectionSize(min(spec.minimum_width for spec in columns))
    header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    header.viewport().setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)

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

    controller = _TableColumnLayoutController(
        header=header,
        store=store,
        settings_key=settings_key,
        schema_id=schema_id,
        columns=columns,
    )
    handle = TableColumnLayoutHandle(
        settings_key=settings_key,
        schema_id=schema_id,
        _header=header,
        _columns=columns,
        _settings=store,
        _controller=controller,
    )
    controller._handle = handle
    controller.setObjectName(_CONTROLLER_TYPE_NAME)
    setattr(header, _HEADER_ACTIVE_CONTROLLER_ATTR, controller)
    setattr(table, _TABLE_COLUMN_LAYOUT_HANDLE_ATTR, handle)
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
