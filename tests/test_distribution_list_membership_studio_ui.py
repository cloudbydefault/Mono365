"""Distribution List Membership studio UI (v0.23)."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QPushButton,
)

from mono365.actions.distribution_list_membership import CONFIRMATION_TOKEN
from mono365.actions.plan import (
    ActionExecutionResult,
    ActionPlan,
    ActionPlanTarget,
    ActionPreflight,
    ActionStatus,
    ActionTargetResult,
    TargetEligibility,
    TargetOutcome,
    VerificationState,
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.ui.distribution_list_membership_studio import (
    STUDIO_PAGE_GROUPS,
    STUDIO_PAGE_RESULTS,
    STUDIO_PAGE_REVIEW,
    STUDIO_PAGE_USERS,
    DistributionListMembershipStudio,
)
from mono365.ui.main_window import MainWindow
from tests.distribution_group_delegation_fakes import DL_ID, group as dl_group
from tests.shared_mailbox_delegation_fakes import TENANT, delegate


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def _studio() -> DistributionListMembershipStudio:
    return DistributionListMembershipStudio()


def test_hub_opens_membership_studio_not_permission_studio(tmp_path: Path, qapp) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    window._open_distribution_list_membership_studio()
    assert window._dl_membership_studio.isVisible()
    assert window._dl_membership_studio.windowTitle() == "Distribution List Membership"
    assert "Add or remove users on Exchange distribution lists" in window._dl_membership_studio._subtitle.text()
    assert not window._exchange_studio.isVisible()
    window._dl_membership_studio.close()
    window.close()


def test_wizard_has_exactly_four_steps(qapp) -> None:
    studio = _studio()
    assert studio._stack.count() == 4
    labels = [label.text() for label in studio._step_indicator._labels]
    assert labels == [
        "1 · Distribution lists",
        "2 · Users",
        "3 · Review",
        "4 · Results",
    ]
    studio.close()


def test_no_permission_controls_or_exchange_permission_language(qapp) -> None:
    studio = _studio()
    combos = studio.findChildren(QComboBox)
    assert combos == []
    texts = [widget.text() for widget in studio.findChildren(QPushButton)]
    joined = " ".join(texts)
    assert "Apply Exchange permissions" not in joined
    assert studio._confirm_help.text() == "Type APPLY MEMBERSHIP to confirm:"
    assert studio._confirm.placeholderText() == "APPLY MEMBERSHIP"
    assert "EXCHANGE PERMISSIONS" not in studio._confirm.placeholderText()
    assert studio._apply.text() == "Apply membership changes"
    htmlish = studio.windowTitle() + studio._subtitle.text()
    assert "Permission Studio" not in htmlish
    assert "Send As" not in htmlish
    studio.close()


def test_confirmation_token_is_apply_membership(qapp) -> None:
    studio = _studio()
    assert CONFIRMATION_TOKEN == "APPLY MEMBERSHIP"
    studio._confirm.setText("ADD MEMBERS")
    assert not studio.confirmation_token_matches()
    studio._confirm.setText("EXCHANGE PERMISSIONS")
    assert not studio.confirmation_token_matches()
    studio._confirm.setText("APPLY MEMBERSHIP")
    assert studio.confirmation_token_matches()
    studio.close()


def test_preparing_clears_on_present_review(qapp) -> None:
    studio = _studio()
    studio.set_preparing(True)
    assert studio.is_preparing() is True
    studio.present_review(None, None, None)
    assert studio.is_preparing() is False
    studio.close()


def test_preparing_clears_on_prepare_error(qapp) -> None:
    studio = _studio()
    studio.set_preparing(True)
    studio.show_prepare_error("Membership could not be read.")
    assert studio.is_preparing() is False
    assert "could not be read" in studio._review_status.text()
    studio.close()


def test_preparing_clears_on_finish_preparing_after_exception(qapp) -> None:
    studio = _studio()
    studio.set_preparing(True)
    try:
        raise RuntimeError("boom")
    except RuntimeError as error:
        studio.finish_preparing()
        studio.show_prepare_error(str(error))
    assert studio.is_preparing() is False
    studio.close()


def test_review_and_results_are_membership_only(qapp) -> None:
    from datetime import datetime

    from mono365.actions.distribution_list_membership import (
        DistributionListGroup,
        DistributionListMembershipChangeKind,
        DistributionListMembershipScope,
        DistributionListMembershipTarget,
        DistributionListUser,
    )
    from mono365.actions.models import RiskLevel
    from mono365.graph.models import OperatorIdentity

    source = dl_group()
    person = delegate()

    group = DistributionListGroup(
        exchange_identity=source.exchange_identity,
        display_name="Executives",
        alias=source.alias,
        primary_smtp_address=source.primary_smtp_address,
        external_directory_object_id=source.external_directory_object_id,
        recipient_type_details=source.recipient_type_details,
    )
    user = DistributionListUser(
        exchange_identity=person.exchange_identity,
        object_id=person.object_id,
        display_name="Allan Deyoung",
        user_principal_name=person.user_principal_name,
        primary_smtp_address=person.primary_smtp_address,
    )
    target = DistributionListMembershipTarget(
        group=group,
        user=user,
        change_kind=DistributionListMembershipChangeKind.ADD,
        current_is_member=False,
    )
    scope = DistributionListMembershipScope(
        tenant_id=TENANT,
        graph_generation=1,
        exchange_epoch=1,
        add_groups=(group,),
        remove_groups=(),
        targets=(target,),
        mutations=(),
    )
    plan_target = ActionPlanTarget(
        target=ActionTarget(
            target_type="exchange_group_membership",
            object_id="x",
            display_name="Executives",
            user_principal_name=user.user_principal_name,
            origin=ActionTargetOrigin.TOOL_LIVE,
            exchange_mailbox_identity=DL_ID,
            exchange_delegate_identity=user.exchange_identity,
            exchange_delegate_display_name="Allan Deyoung",
        ),
        eligibility=TargetEligibility.ELIGIBLE,
        live_state="Resolved",
        current_state="Not a member",
        planned_change="Add as member",
    )
    plan = ActionPlan(
        operation_id="op",
        action_id="exchange.distribution_list_members",
        action_label="Manage distribution list members",
        tenant_id=TENANT,
        operator=OperatorIdentity(
            object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        created_at=datetime(2026, 10, 1, 12, 0),
        status=ActionStatus.PREVIEW_READY,
        targets=(plan_target,),
        required_capabilities=frozenset(),
        risk_level=RiskLevel.SENSITIVE,
    )
    preflight = ActionPreflight(
        ready_for_preview=True,
        blocked_reason=None,
        missing_capabilities=frozenset(),
    )
    studio = _studio()
    studio.present_review(plan, preflight, scope)
    html = studio._review_browser.toHtml()
    assert "Add as member" in html or "Add" in html
    assert "Send As" not in html
    assert "Send on Behalf" not in html
    execution = ActionExecutionResult(
        operation_id="op",
        action_id="exchange.distribution_list_members",
        status=ActionStatus.SUCCEEDED,
        completed_at=datetime(2026, 10, 1, 12, 1),
        target_results=(
            ActionTargetResult(
                target=plan_target.target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                requested_change="Add member",
            ),
        ),
    )
    studio.present_results(execution)
    results_html = studio._results_browser.toHtml()
    assert "Allan Deyoung" in results_html
    assert "Verified in Exchange" in results_html
    assert "Send As" not in results_html
    assert "Manage delegates" not in results_html
    studio.close()


def test_users_page_uses_user_not_delegate_heading(qapp) -> None:
    studio = _studio()
    studio.show_users_page()
    assert studio.workflow_page == STUDIO_PAGE_USERS
    assert studio._users_heading.text() == "Select users"
    studio.close()


def test_back_after_prepare_error_unlocks(qapp) -> None:
    studio = _studio()
    studio.set_preparing(True)
    studio.show_review_page()
    studio.show_prepare_error("boom")
    assert studio._review_back.isEnabled()
    studio.show_users_page()
    assert studio.workflow_page == STUDIO_PAGE_USERS
    studio.close()


def test_close_after_prepare_failure_allowed(qapp) -> None:
    studio = _studio()
    studio.set_preparing(True)
    studio.show_prepare_error("boom")
    studio.close()
    assert not studio.isVisible()
    assert studio.is_preparing() is False


def test_close_while_preparing_does_not_trap_window(qapp) -> None:
    studio = _studio()
    studio.set_preparing(True)
    studio.close()
    assert not studio.isVisible()
    assert studio.is_preparing() is False


def test_main_window_prepare_failure_clears_preparing(tmp_path: Path, qapp) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    window._dl_membership_studio_prepare_pending = True
    window._dl_membership_studio.set_preparing(True)
    window._action_preparation_failed("Membership could not be read.")
    assert window._dl_membership_studio.is_preparing() is False
    assert window._dl_membership_studio_prepare_pending is False
    window._dl_membership_studio.close()
    window.close()


def test_main_window_presents_review_when_not_ready_for_preview(
    tmp_path: Path, qapp
) -> None:
    from datetime import datetime

    from mono365.actions.models import RiskLevel
    from mono365.graph.models import OperatorIdentity

    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    window._dl_membership_studio_prepare_pending = True
    window._dl_membership_studio.set_preparing(True)
    plan = ActionPlan(
        operation_id="op-hang",
        action_id="exchange.distribution_list_members",
        action_label="Manage distribution list members",
        tenant_id=TENANT,
        operator=OperatorIdentity(
            object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        created_at=datetime(2026, 10, 1, 12, 0),
        status=ActionStatus.BLOCKED,
        targets=(),
        required_capabilities=frozenset(),
        risk_level=RiskLevel.SENSITIVE,
    )
    preflight = ActionPreflight(
        ready_for_preview=False,
        blocked_reason="Membership could not be read.",
        missing_capabilities=frozenset(),
    )
    window._action_flow._plan = plan
    window._action_preflight_changed(preflight)
    assert window._dl_membership_studio.is_preparing() is False
    assert window._dl_membership_studio.workflow_page == STUDIO_PAGE_REVIEW
    window._dl_membership_studio.close()
    window.close()


def test_main_window_busy_changed_recovers_stuck_preparing(
    tmp_path: Path, qapp
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    window._dl_membership_studio_prepare_pending = True
    window._dl_membership_studio.set_preparing(True)
    window._action_flow._plan = None
    window._action_busy_changed(False)
    assert window._dl_membership_studio.is_preparing() is False
    assert window._dl_membership_studio_prepare_pending is False
    window._dl_membership_studio.close()
    window.close()


def test_unexpected_studio_review_exception_unlocks(tmp_path: Path, qapp) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    window._dl_membership_studio.show()
    window._dl_membership_studio.set_preparing(True)
    window._studio_review_distribution_list_members(object())
    assert window._dl_membership_studio.is_preparing() is False
    window._dl_membership_studio.close()
    window.close()


def test_action_center_confirm_token_is_apply_membership(qapp) -> None:
    from datetime import datetime

    from mono365.actions.models import RiskLevel
    from mono365.graph.models import OperatorIdentity
    from mono365.ui.action_workflow import ActionConfirmDialog

    plan = ActionPlan(
        operation_id="op",
        action_id="exchange.distribution_list_members",
        action_label="Manage distribution list members",
        tenant_id=TENANT,
        operator=OperatorIdentity(
            object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        created_at=datetime(2026, 10, 1, 12, 0),
        status=ActionStatus.PREVIEW_READY,
        targets=(),
        required_capabilities=frozenset(),
        risk_level=RiskLevel.SENSITIVE,
    )
    dialog = ActionConfirmDialog(plan)
    labels = " ".join(widget.text() for widget in dialog.findChildren(QLabel))
    assert "Type APPLY MEMBERSHIP to confirm:" in labels
    assert "EXCHANGE PERMISSIONS" not in labels
    typed = dialog.findChild(QLineEdit)
    box = dialog.findChild(QDialogButtonBox)
    execute = box.button(QDialogButtonBox.StandardButton.Yes)
    typed.setText("ADD MEMBERS")
    assert execute.isEnabled() is False
    typed.setText("APPLY MEMBERSHIP")
    assert execute.isEnabled() is True
    dialog.close()


def _hit(*, identity=DL_ID, name="Executives", smtp="exec@contoso.com", object_id="dl-guid"):
    from mono365.exchange.models import ExchangeDistributionGroupSearchResult

    return ExchangeDistributionGroupSearchResult(
        exchange_identity=identity,
        display_name=name,
        alias="exec",
        primary_smtp_address=smtp,
        external_directory_object_id=object_id,
        recipient_type_details="MailUniversalDistributionGroup",
    )


def test_groups_page_has_add_and_remove_panels(qapp) -> None:
    studio = _studio()
    assert studio._add_panel.title() == "Add membership to"
    assert studio._remove_panel.title() == "Remove membership from"
    assert studio._mailbox_continue.isEnabled() is False
    studio.close()


def test_continue_enabled_for_add_only_or_remove_only(qapp) -> None:
    studio = _studio()
    studio._add_panel._hits = [_hit()]
    studio._add_panel._remember = studio._remember_group
    studio._add_panel._refresh_table()
    studio._add_panel.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert studio._mailbox_continue.isEnabled() is True
    studio._add_panel.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert studio._mailbox_continue.isEnabled() is False
    studio._remove_panel._hits = [_hit(identity="other", object_id="other-guid", name="Other")]
    studio._remove_panel._remember = studio._remember_group
    studio._remove_panel._refresh_table()
    studio._remove_panel.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert studio._mailbox_continue.isEnabled() is True
    studio.close()


def test_mutual_exclusion_disables_same_dl_on_other_panel(qapp) -> None:
    studio = _studio()
    hit = _hit()
    studio._add_panel._hits = [hit]
    studio._remove_panel._hits = [hit]
    studio._add_panel._remember = studio._remember_group
    studio._remove_panel._remember = studio._remember_group
    studio._add_panel._refresh_table()
    studio._remove_panel._refresh_table()
    studio._add_panel.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert studio._add_panel.selected_keys
    flags = studio._remove_panel.table.item(0, 0).flags()
    assert not (flags & Qt.ItemFlag.ItemIsUserCheckable)
    studio.close()
