"""Exchange group identity and recipient-type TOCTOU tests."""

from __future__ import annotations

from mono365.actions.offboarding_inventory import ExchangeGroupKind
from mono365.exchange.group_validation import validate_exchange_group_for_removal
from mono365.exchange.models import ExchangeGroupSnapshot


def _snapshot(**kwargs: object) -> ExchangeGroupSnapshot:
    defaults = {
        "identity": "g@contoso.com",
        "display_name": "G",
        "primary_smtp_address": "g@contoso.com",
        "recipient_type_details": "MailUniversalDistributionGroup",
        "is_dynamic": False,
        "external_directory_object_id": "g1",
        "is_dir_synced": False,
    }
    defaults.update(kwargs)
    return ExchangeGroupSnapshot(**defaults)  # type: ignore[arg-type]


def test_identity_match_allowed() -> None:
    assert (
        validate_exchange_group_for_removal(
            _snapshot(),
            frozen_graph_group_id="g1",
            frozen_exchange_kind=ExchangeGroupKind.DISTRIBUTION,
        )
        is None
    )


def test_identity_mismatch_blocked() -> None:
    msg = validate_exchange_group_for_removal(
        _snapshot(external_directory_object_id="g2"),
        frozen_graph_group_id="g1",
        frozen_exchange_kind=ExchangeGroupKind.DISTRIBUTION,
    )
    assert msg is not None
    assert "no longer matches" in msg.casefold()


def test_dir_sync_blocked() -> None:
    msg = validate_exchange_group_for_removal(
        _snapshot(is_dir_synced=True),
        frozen_graph_group_id="g1",
        frozen_exchange_kind=ExchangeGroupKind.DISTRIBUTION,
    )
    assert msg is not None
    assert "directory-synchronized" in msg


def test_dynamic_blocked() -> None:
    msg = validate_exchange_group_for_removal(
        _snapshot(
            recipient_type_details="DynamicDistributionGroup",
            is_dynamic=True,
        ),
        frozen_graph_group_id="g1",
        frozen_exchange_kind=ExchangeGroupKind.DISTRIBUTION,
    )
    assert msg is not None


def test_kind_mismatch_blocked() -> None:
    msg = validate_exchange_group_for_removal(
        _snapshot(recipient_type_details="MailUniversalSecurityGroup"),
        frozen_graph_group_id="g1",
        frozen_exchange_kind=ExchangeGroupKind.DISTRIBUTION,
    )
    assert msg is not None
    assert "type changed" in msg.casefold()
