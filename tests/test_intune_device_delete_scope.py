"""Intune delete scope policy — Retire/Wipe separation and limits."""

from __future__ import annotations

from mono365.actions.intune_cleanup import IntuneCleanupEligibility, IntuneDeleteEffect
from mono365.actions.intune_device_delete import (
    MAX_INTUNE_DELETE_RETIRE_TARGETS,
    MIXED_EFFECT_MESSAGE,
    NO_SELECTION_MESSAGE,
    RETIRE_LIMIT_MESSAGE,
    WIPE_LIMIT_MESSAGE,
    validate_intune_delete_selection,
)
from tests.intune_device_delete_fakes import candidate, wipe_candidate


from mono365.actions.definitions import ACTION_DELETE_INTUNE_DEVICES, capabilities_for_action
from mono365.graph.capabilities import GraphCapability


def test_intune_delete_required_capabilities() -> None:
    assert capabilities_for_action(ACTION_DELETE_INTUNE_DEVICES) == frozenset(
        {
            GraphCapability.INTUNE_MANAGED_DEVICES_READ,
            GraphCapability.MANAGED_DEVICES_READWRITE,
        }
    )


def test_retire_one_target_allowed() -> None:
    assert validate_intune_delete_selection((candidate("md-1"),)) is None


def test_retire_25_targets_allowed() -> None:
    selected = tuple(
        candidate(f"md-{index}", serial=f"SN{index:03d}")
        for index in range(MAX_INTUNE_DELETE_RETIRE_TARGETS)
    )
    assert validate_intune_delete_selection(selected) is None


def test_retire_26_targets_blocked() -> None:
    selected = tuple(
        candidate(f"md-{index}", serial=f"SN{index:03d}")
        for index in range(MAX_INTUNE_DELETE_RETIRE_TARGETS + 1)
    )
    assert validate_intune_delete_selection(selected) == RETIRE_LIMIT_MESSAGE


def test_wipe_one_target_allowed() -> None:
    assert validate_intune_delete_selection((wipe_candidate(),)) is None


def test_wipe_two_targets_blocked() -> None:
    selected = (
        wipe_candidate("md-w1"),
        candidate(
            "md-w2",
            serial="AND002",
            effect=IntuneDeleteEffect.WIPE,
            os_name="Android",
            enrollment="androidEnterpriseFullyManaged",
        ),
    )
    assert validate_intune_delete_selection(selected) == WIPE_LIMIT_MESSAGE


def test_mixed_retire_and_wipe_blocked() -> None:
    selected = (candidate("md-1"), wipe_candidate())
    assert validate_intune_delete_selection(selected) == MIXED_EFFECT_MESSAGE


def test_no_selected_targets_blocked() -> None:
    assert validate_intune_delete_selection(()) == NO_SELECTION_MESSAGE


def test_non_eligible_blocked() -> None:
    row = candidate(
        eligibility=IntuneCleanupEligibility.WARNING_RECENT,
    )
    assert validate_intune_delete_selection((row,)) is not None
