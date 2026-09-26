"""Enterprise App post-DELETE read-only verification polling."""

from unittest.mock import MagicMock, patch

from mono365.actions.offboarding_advanced_inventory import AppAssignmentSource, EnterpriseAppAssignmentInventory
from mono365.actions.operations_offboarding_advanced import execute_remove_enterprise_app
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphErrorDetails, GraphNetworkError
from mono365.graph.mutation import GraphMutationClient, GraphMutationResult

TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def _target() -> ActionTarget:
    return ActionTarget(
        target_type="user",
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
    )


def _direct_app() -> EnterpriseAppAssignmentInventory:
    return EnterpriseAppAssignmentInventory(
        assignment_id="a1",
        resource_id="r1",
        display_name="Salesforce",
        principal_id=TARGET,
        assignment_source=AppAssignmentSource.DIRECT,
    )


def _fake_clock() -> tuple[dict[str, float], callable]:
    state = {"t": 0.0}

    def clock() -> float:
        return state["t"]

    def tick(seconds: float) -> None:
        state["t"] += seconds

    return state, tick


def test_app_delete_verified_immediately() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user_app_role_assignment.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="r1",
        payload=None,
    )
    _, tick = _fake_clock()
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_enterprise_apps",
        side_effect=[((_direct_app(),), True), ((), True)],
    ):
        result = execute_remove_enterprise_app(
            _target(),
            mutation,
            MagicMock(),
            assignment=_direct_app(),
            sleep=tick,
            clock=lambda: 0.0,
        )
    mutation.delete_user_app_role_assignment.assert_called_once()
    assert result.verification is VerificationState.VERIFIED_SUCCESS


def test_app_delete_verified_after_several_polls() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user_app_role_assignment.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="r1",
        payload=None,
    )
    state, tick = _fake_clock()
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_enterprise_apps",
        side_effect=[
            ((_direct_app(),), True),
            ((_direct_app(),), True),
            ((_direct_app(),), True),
            ((), True),
        ],
    ):
        result = execute_remove_enterprise_app(
            _target(),
            mutation,
            MagicMock(),
            assignment=_direct_app(),
            sleep=tick,
            clock=lambda: state["t"],
        )
    assert result.verification is VerificationState.VERIFIED_SUCCESS
    assert state["t"] > 0


def test_app_delete_still_present_after_poll_verification_failed() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user_app_role_assignment.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="r1",
        payload=None,
    )
    state, tick = _fake_clock()
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_enterprise_apps",
        side_effect=lambda *_a, **_k: ((_direct_app(),), True),
    ):
        with patch(
            "mono365.actions.operations_offboarding_advanced.poll_until",
            return_value=False,
        ):
            result = execute_remove_enterprise_app(
                _target(),
                mutation,
                MagicMock(),
                assignment=_direct_app(),
                sleep=tick,
                clock=lambda: state["t"],
            )
    mutation.delete_user_app_role_assignment.assert_called_once()
    assert result.verification is VerificationState.VERIFICATION_FAILED


def test_app_delete_read_unavailable_uncertain() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user_app_role_assignment.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="r1",
        payload=None,
    )
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_enterprise_apps",
        side_effect=[((_direct_app(),), True), ((), False)],
    ):
        with patch(
            "mono365.actions.operations_offboarding_advanced.poll_until",
            return_value=False,
        ):
            result = execute_remove_enterprise_app(
                _target(),
                mutation,
                MagicMock(),
                assignment=_direct_app(),
                sleep=lambda _s: None,
                clock=lambda: 0.0,
            )
    assert result.outcome is TargetOutcome.UNCERTAIN


def test_app_network_ambiguity_eventually_absent() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user_app_role_assignment.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "timeout")
    )
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_enterprise_apps",
        side_effect=[((_direct_app(),), True), ((), True)],
    ):
        result = execute_remove_enterprise_app(
            _target(),
            mutation,
            MagicMock(),
            assignment=_direct_app(),
            sleep=lambda _s: None,
            clock=lambda: 0.0,
        )
    mutation.delete_user_app_role_assignment.assert_called_once()
    assert result.verification is VerificationState.VERIFIED_SUCCESS


def test_app_network_ambiguity_still_present_uncertain() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user_app_role_assignment.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "timeout")
    )
    with patch(
        "mono365.actions.operations_offboarding_advanced.discover_enterprise_apps",
        side_effect=lambda *_a, **_k: ((_direct_app(),), True),
    ):
        with patch(
            "mono365.actions.operations_offboarding_advanced.poll_until",
            return_value=False,
        ):
            result = execute_remove_enterprise_app(
                _target(),
                mutation,
                MagicMock(),
                assignment=_direct_app(),
                sleep=lambda _s: None,
                clock=lambda: 0.0,
            )
    assert result.outcome is TargetOutcome.UNCERTAIN
    mutation.delete_user_app_role_assignment.assert_called_once()
