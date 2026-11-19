"""Operator Console shared widgets, keyboard activation, and shell navigation."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QAbstractButton, QApplication, QLabel

from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.ui.main_window import MainWindow
from mono365.ui.theme import COLORS
from mono365.ui.views.home import HomeView
from mono365.ui.widgets import (
    ActionCard,
    BrandMark,
    ElidingLabel,
    NavItem,
    PageHeader,
    ResultBanner,
    SelectionChip,
    StatusChip,
    WorkPanel,
    WorkflowStepper,
    icon_registry,
)
from mono365.ui.widgets.icons import BRAND_MARK_LOGICAL_PX, brand_mark_pixmap


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _main_window(tmp_path: Path) -> MainWindow:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    return MainWindow(paths, SettingsStore(paths.settings_file))


def test_action_card_is_native_button_and_activates_from_keyboard(qapp) -> None:
    card = ActionCard(
        "Identity",
        "Users and sign-in operations",
        icon_name="user",
        accent=COLORS["accent"],
    )
    assert isinstance(card, QAbstractButton)
    activated: list[str] = []
    card.clicked.connect(lambda: activated.append("click"))
    card.show()
    card.setFocus(Qt.FocusReason.TabFocusReason)
    QTest.keyClick(card, Qt.Key.Key_Return)
    QTest.keyClick(card, Qt.Key.Key_Enter)
    QTest.keyClick(card, Qt.Key.Key_Space)
    assert activated == ["click", "click", "click"]
    assert card.title() == "Identity"
    labels = [widget.text() for widget in card.findChildren(QLabel)]
    assert "Open →" in labels
    card.close()


def test_nav_item_keyboard_and_selected_state(qapp) -> None:
    item = NavItem("Home", icon_name="house", icon_color=COLORS["muted"])
    activated: list[bool] = []
    item.clicked.connect(lambda checked=False: activated.append(True))
    item.show()
    item.setFocus(Qt.FocusReason.TabFocusReason)
    QTest.keyClick(item, Qt.Key.Key_Space)
    item.setChecked(True)
    assert activated
    assert item.isChecked()
    item.close()


def test_status_chip_preserves_full_text_and_elides(qapp) -> None:
    chip = StatusChip("Graph: Connected · admin@example.test", tone="ok", max_width=120)
    chip.show()
    qapp.processEvents()
    assert chip.text() == "Graph: Connected · admin@example.test"
    assert chip.tone() == "ok"
    assert chip.toolTip() == chip.text()
    assert chip._label.text().endswith("…") or chip._label.text() != chip.text()
    chip.set_tone("bad")
    assert chip.tone() == "bad"
    chip.close()


def test_icon_registry_renders_phosphor_subset(qapp) -> None:
    registry = icon_registry()
    pixmap = registry.pixmap("house", COLORS["accent"], 18)
    assert not pixmap.isNull()
    assert pixmap.width() == 18
    assert "house" in registry.names()
    assert "LICENSE" not in registry.names()


def test_page_header_and_deferred_widgets(qapp) -> None:
    header = PageHeader("Home", "Choose an operational action.")
    labels = [widget.text() for widget in header.findChildren(QLabel)]
    assert "Home" in labels
    panel = WorkPanel("Add groups", accent=COLORS["teal"])
    chip = SelectionChip("Allan Deyoung")
    stepper = WorkflowStepper(("Select", "Review", "Confirm"))
    banner = ResultBanner("Verified", "3 memberships added.", tone="ok")
    assert panel.body() is not None
    assert chip.findChildren(QLabel)
    stepper.set_active(1)
    stepper.set_step_text(0, "Shared mailbox")
    assert stepper._labels[0].text() == "Shared mailbox"
    assert banner.findChildren(QLabel)


def test_home_action_cards_emit_navigation_signals(qapp) -> None:
    home = HomeView()
    received: list[str] = []
    home.open_identity_requested.connect(lambda: received.append("identities"))
    home.open_devices_requested.connect(lambda: received.append("devices"))
    cards = home.findChildren(ActionCard)
    assert [card.title() for card in cards] == [
        "Identity",
        "Access",
        "Devices & Assets",
        "Exchange",
        "Tools",
    ]
    home._identity_card.click()
    home._devices_card.click()
    assert received == ["identities", "devices"]
    home.close()


def test_shell_sidebar_and_header_match_operator_console(tmp_path: Path, qapp) -> None:
    window = _main_window(tmp_path)
    labels = [widget.text() for widget in window.findChildren(QLabel)]
    assert "Mono365" in labels
    assert "Operator Console" in labels
    assert "WORKFLOWS" in labels
    assert "OPERATIONS" in labels
    assert isinstance(window._navigation_buttons["home"], NavItem)
    assert isinstance(window._tenant_status, StatusChip)
    assert isinstance(window._graph_status, StatusChip)
    assert isinstance(window._report_status, StatusChip)
    window._navigation_buttons["devices"].click()
    assert window._stack.currentWidget() is window._devices_view
    assert window._navigation_buttons["devices"].isChecked()
    assert not window._navigation_buttons["home"].isChecked()
    window._home_view._identity_card.click()
    assert window._stack.currentWidget() is window._identities_view
    window.close()


def test_home_cards_reflow_at_compact_width(qapp) -> None:
    from PyQt6.QtCore import QSize
    from PyQt6.QtGui import QResizeEvent

    home = HomeView()
    home.resize(700, 600)
    home.resizeEvent(QResizeEvent(QSize(700, 600), QSize(1200, 800)))
    assert home._columns == 2
    home.resize(1100, 800)
    home.resizeEvent(QResizeEvent(QSize(1100, 800), QSize(700, 600)))
    assert home._columns == 3
    home.close()


def test_brand_mark_uses_device_pixel_ratio(qapp) -> None:
    from PyQt6.QtGui import QPixmap

    from mono365.core.resources import application_png_icon

    source = QPixmap(str(application_png_icon()))
    assert not source.isNull()
    assert source.width() >= 256
    retina = brand_mark_pixmap(
        BRAND_MARK_LOGICAL_PX, device_pixel_ratio=2.0, source=source
    )
    assert retina.devicePixelRatio() == 2.0
    assert retina.width() == BRAND_MARK_LOGICAL_PX * 2
    mark = BrandMark()
    assert mark.width() == BRAND_MARK_LOGICAL_PX
    mark.close()


def test_eliding_label_preserves_full_text(qapp) -> None:
    label = ElidingLabel("Access / Manage Group Memberships")
    label.resize(80, 24)
    qapp.processEvents()
    assert label.text() == "Access / Manage Group Memberships"
    label.close()


def test_nested_breadcrumb_for_group_memberships(tmp_path: Path, qapp) -> None:
    window = _main_window(tmp_path)
    window.navigate_to("access")
    assert window._title.isHidden()
    assert window._title.text() == "Access"
    window._access_view.open_manage_group_memberships()
    assert window._title.isHidden() is False
    assert window._header_spacer.isHidden()
    assert window._title.text() == "Access / Manage Group Memberships"
    window._access_view.manage_group_memberships_view.back_requested.emit()
    qapp.processEvents()
    assert window._title.isHidden()
    assert window._header_spacer.isHidden() is False
    window.close()


def test_nested_breadcrumb_for_tools(tmp_path: Path, qapp) -> None:
    window = _main_window(tmp_path)
    window.navigate_to("tools")
    assert window._title.isHidden()
    window._tools_view.open_resolve_upns()
    assert window._title.text() == "Tools / Resolve UPNs"
    assert window._title.isHidden() is False
    window._tools_view.resolve_upns_view.back_requested.emit()
    qapp.processEvents()
    assert window._title.isHidden()
    window.close()


def test_nested_breadcrumb_does_not_leak_onto_other_sections(
    tmp_path: Path, qapp
) -> None:
    window = _main_window(tmp_path)
    window.navigate_to("settings")
    window._tools_view.open_resolve_upns()
    qapp.processEvents()
    assert window._title.isHidden()
    assert window._stack.currentWidget() is window._settings_view
    window.close()


def test_exchange_and_tools_hubs_use_action_cards(qapp) -> None:
    from mono365.ui.views.exchange import ExchangeHubPage
    from mono365.ui.views.tools import ToolsHubPage

    exchange = ExchangeHubPage()
    tools = ToolsHubPage()
    assert [card.title() for card in exchange.findChildren(ActionCard)] == [
        "Shared mailbox permissions",
        "Distribution List members",
    ]
    assert [card.title() for card in tools.findChildren(ActionCard)] == [
        "Resolve UPNs",
        "Resolve Devices / Serials",
        "Compare User Groups",
        "Compare Entra Roles",
        "Revoke Temporary Access Pass",
        "TAP Management",
        "Export Teams Chats",
    ]
    exchange.close()
    tools.close()


def test_review_changes_is_primary_on_memberships(qapp) -> None:
    from mono365.ui.views.manage_group_memberships import ManageGroupMembershipsView

    view = ManageGroupMembershipsView()
    assert view._review.text() == "Review Changes"
    assert view._review.objectName() == "PrimaryAction"
    assert isinstance(view._add_panel, WorkPanel)
    assert isinstance(view._remove_panel, WorkPanel)
    view.close()
