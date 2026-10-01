from mono365.actions.autopilot_assignment import (
    AutopilotAssignmentIntent,
    classify_autopilot_assignment_intent,
)


def test_intent_assign_when_unassigned() -> None:
    assert (
        classify_autopilot_assignment_intent(None, "alex@contoso.com")
        is AutopilotAssignmentIntent.ASSIGN
    )
    assert (
        classify_autopilot_assignment_intent("  ", "alex@contoso.com")
        is AutopilotAssignmentIntent.ASSIGN
    )


def test_intent_no_change_case_insensitive() -> None:
    assert (
        classify_autopilot_assignment_intent(
            "AlexW@contoso.com",
            "alexw@CONTOSO.COM",
        )
        is AutopilotAssignmentIntent.NO_CHANGE
    )


def test_intent_reassign() -> None:
    assert (
        classify_autopilot_assignment_intent(
            "Adele@contoso.com",
            "Alex@contoso.com",
        )
        is AutopilotAssignmentIntent.REASSIGN
    )
