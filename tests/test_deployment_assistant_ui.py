"""Deployment Assistant Settings UI states (offscreen Qt)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.core.deployment import DeploymentConfig
from mono365.deployment.models import ReadinessState
from mono365.deployment.permission_catalog import desired_delegated_scopes
from mono365.deployment.service import DeploymentAssistantService, NO_CHANGES_REQUIRED
from mono365.ui.deployment_review import DeploymentReviewDialog
from mono365.ui.deployment_setup import (
    CONFIGURE_CONFIRMATION,
    CONSENT_CONFIRMATION,
    DeploymentSetupDialog,
)
from tests.test_deployment_assistant import (
    CLIENT,
    TENANT,
    FakeRunner,
    _application,
    _deployment,
    _grant,
    _inspect,
    _write_from_application,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_opening_dialog_does_not_inspect(qapp: QApplication) -> None:
    runner = FakeRunner()
    dialog = DeploymentSetupDialog(
        _deployment(),
        assistant=DeploymentAssistantService(runner),
        synchronous=True,
    )
    assert runner.operations == []
    assert "not checked" in dialog.status_summary.text().casefold()
    dialog.close()


def test_assistant_disabled_until_valid_guids(qapp: QApplication) -> None:
    dialog = DeploymentSetupDialog(synchronous=True)
    assert not dialog.check_button.isEnabled()
    dialog.tenant_id.setText("not-a-guid")
    dialog.client_id.setText(CLIENT)
    assert not dialog.check_button.isEnabled()
    dialog.tenant_id.setText(TENANT)
    dialog.client_id.setText(CLIENT)
    assert dialog.check_button.isEnabled()
    dialog.close()


def test_check_renders_ready_and_partial_states(qapp: QApplication) -> None:
    runner = FakeRunner()
    scopes = desired_delegated_scopes()
    runner.inspect_payload = _inspect(
        application=_application(),
        grants=(_grant(" ".join(scopes)),),
    )
    dialog = DeploymentSetupDialog(
        _deployment(),
        assistant=DeploymentAssistantService(runner),
        synchronous=True,
    )
    dialog.check_button.click()
    assert dialog.readiness is not None
    assert dialog.readiness.state is ReadinessState.READY
    assert "READY" in dialog.status_summary.text()
    assert "23 / 23" in dialog.permission_status.text()
    dialog.close()

    runner.inspect_payload = _inspect(application=_application(scopes=scopes[:4]))
    dialog = DeploymentSetupDialog(
        _deployment(),
        assistant=DeploymentAssistantService(runner),
        synchronous=True,
    )
    dialog.check_button.click()
    assert dialog.readiness is not None
    assert dialog.readiness.state is ReadinessState.PARTIAL
    assert "Partial" in dialog.status_summary.text()
    dialog.close()


def test_blocked_wrong_tenant_ui(qapp: QApplication) -> None:
    runner = FakeRunner()
    runner.inspect_payload = _inspect(
        application=_application(),
        tenant="33333333-3333-4333-8333-333333333333",
        blocked=True,
    )
    dialog = DeploymentSetupDialog(
        _deployment(),
        assistant=DeploymentAssistantService(runner),
        synchronous=True,
    )
    dialog.check_button.click()
    assert "Blocked" in dialog.status_summary.text()
    assert "Wrong tenant" in dialog.tenant_status.text()
    dialog.close()


def test_configure_idempotent_ui_does_not_open_review_when_complete(
    qapp: QApplication,
) -> None:
    runner = FakeRunner()
    runner.inspect_payload = _inspect(application=_application())
    dialog = DeploymentSetupDialog(
        _deployment(),
        assistant=DeploymentAssistantService(runner),
        synchronous=True,
    )
    reviews: list[str] = []

    def handler(**kwargs: object) -> bool:
        reviews.append(str(kwargs.get("token")))
        return True

    dialog._review_handler = handler
    dialog.configure_button.click()
    assert dialog.feedback.text() == NO_CHANGES_REQUIRED
    assert reviews == []
    assert "configure" not in runner.operations
    dialog.close()


def test_configure_review_lists_missing_scopes(qapp: QApplication) -> None:
    runner = FakeRunner()
    missing = desired_delegated_scopes()[-2:]
    runner.inspect_payload = _inspect(
        application=_application(scopes=desired_delegated_scopes()[:-2])
    )
    runner.write_payload = _write_from_application(_application())
    dialog = DeploymentSetupDialog(
        _deployment(),
        assistant=DeploymentAssistantService(runner),
        synchronous=True,
    )
    captured: dict[str, str] = {}

    def handler(**kwargs: object) -> bool:
        captured["body"] = str(kwargs.get("body"))
        captured["token"] = str(kwargs.get("token"))
        return False

    dialog._review_handler = handler
    dialog.configure_button.click()
    assert captured["token"] == CONFIGURE_CONFIRMATION
    assert missing[0] in captured["body"]
    assert missing[1] in captured["body"]
    assert "configure" not in runner.operations
    dialog.close()


def test_consent_review_requires_grant_consent_token(qapp: QApplication) -> None:
    runner = FakeRunner()
    runner.inspect_payload = _inspect(application=_application(), grants=())
    dialog = DeploymentSetupDialog(
        _deployment(),
        assistant=DeploymentAssistantService(runner),
        synchronous=True,
    )
    captured: dict[str, object] = {}

    def handler(**kwargs: object) -> bool:
        captured.update(kwargs)
        return False

    dialog._review_handler = handler
    dialog.consent_button.click()
    assert captured["token"] == CONSENT_CONFIRMATION
    assert captured["warning"] is True
    assert "tenant-wide" in str(captured["headline"]).casefold()
    assert "consent" not in runner.operations
    dialog.close()


def test_review_dialog_requires_exact_token(qapp: QApplication) -> None:
    dialog = DeploymentReviewDialog(
        title="Configure",
        headline="Review",
        body="User.Read.All",
        confirmation_token=CONFIGURE_CONFIRMATION,
    )
    assert not dialog._ok.isEnabled()
    dialog._confirm.setText("configure app")
    assert not dialog._ok.isEnabled()
    dialog._confirm.setText(CONFIGURE_CONFIRMATION)
    assert dialog._ok.isEnabled()
    dialog.close()


def test_save_still_returns_deployment_config(qapp: QApplication) -> None:
    dialog = DeploymentSetupDialog(synchronous=True)
    dialog.organization_name.setText("Example Corp")
    dialog.tenant_id.setText(TENANT)
    dialog.client_id.setText(CLIENT)
    dialog._save()
    assert dialog.deployment == DeploymentConfig(TENANT, CLIENT, "Example Corp")
    dialog.close()
