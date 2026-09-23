import pytest

from mono365.actions import ActionDefinition, ActionRegistry, RiskLevel


def _definition(**overrides: object) -> ActionDefinition:
    values = {
        "action_id": "identity.disable",
        "label": "Disable identity",
        "target_type": "user",
        "required_graph_scopes": ("User.ReadWrite.All",),
        "risk_level": RiskLevel.SENSITIVE,
        "supports_bulk": False,
        "preview_required": True,
        "supports_verification": True,
    }
    values.update(overrides)
    return ActionDefinition(**values)  # type: ignore[arg-type]


def test_valid_action_definition_and_registry() -> None:
    registry = ActionRegistry()
    definition = _definition()

    registry.register(definition)

    assert registry.get("identity.disable") is definition
    assert registry.all() == (definition,)


def test_action_id_must_be_stable_lowercase_identifier() -> None:
    with pytest.raises(ValueError, match="stable lowercase"):
        _definition(action_id="Disable Identity")


def test_destructive_action_must_require_preview() -> None:
    with pytest.raises(ValueError, match="must require a preview"):
        _definition(
            action_id="identity.delete",
            risk_level=RiskLevel.DESTRUCTIVE,
            preview_required=False,
        )


def test_duplicate_action_registration_is_rejected() -> None:
    registry = ActionRegistry()
    registry.register(_definition())

    with pytest.raises(ValueError, match="already registered"):
        registry.register(_definition())
