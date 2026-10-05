"""Exchange group recipient-type and identity validation for membership changes."""

from __future__ import annotations

from mono365.actions.offboarding_inventory import ExchangeGroupKind
from mono365.exchange.models import ExchangeGroupSnapshot

_RECIPIENT_DISTRIBUTION = "mailuniversaldistributiongroup"
_RECIPIENT_MAIL_SECURITY = "mailuniversalsecuritygroup"
_RECIPIENT_DYNAMIC = "dynamicdistributiongroup"

_IDENTITY_MISMATCH_MESSAGE = (
    "The Exchange group identity no longer matches the group discovered during "
    "preview. No membership change was made."
)
_DIR_SYNC_MESSAGE = (
    "Exchange reports this group as directory-synchronized. Membership must be "
    "changed in the authoritative on-premises directory."
)
_KIND_MISMATCH_MESSAGE = (
    "The Exchange group type changed after preview. No membership change was made."
)
_UNSUPPORTED_TYPE_MESSAGE = (
    "This Exchange group type is not supported for membership changes in Mono365."
)


def validate_exchange_group_for_membership_change(
    snapshot: ExchangeGroupSnapshot,
    *,
    frozen_graph_group_id: str,
    frozen_exchange_kind: ExchangeGroupKind,
) -> str | None:
    """Return a safe block message, or None if mutation may proceed."""
    if snapshot.is_dir_synced:
        return _DIR_SYNC_MESSAGE
    if snapshot.is_dynamic:
        return "Dynamic Distribution Group membership cannot be changed directly."
    type_key = (snapshot.recipient_type_details or "").casefold().replace(" ", "")
    if type_key == _RECIPIENT_DYNAMIC:
        return "Dynamic Distribution Group membership cannot be changed directly."
    expected_type = _expected_recipient_type(frozen_exchange_kind)
    if expected_type is None:
        return _UNSUPPORTED_TYPE_MESSAGE
    if type_key not in {_RECIPIENT_DISTRIBUTION, _RECIPIENT_MAIL_SECURITY}:
        return _UNSUPPORTED_TYPE_MESSAGE
    if type_key != expected_type:
        return _KIND_MISMATCH_MESSAGE
    exchange_oid = snapshot.external_directory_object_id
    if exchange_oid and frozen_graph_group_id:
        if exchange_oid.casefold() != frozen_graph_group_id.casefold():
            return _IDENTITY_MISMATCH_MESSAGE
    return None


def validate_dl_group_membership_mutation(
    snapshot: ExchangeGroupSnapshot,
    *,
    frozen_external_directory_object_id: str | None,
) -> str | None:
    """Preflight for Distribution List membership adds (no Graph group id required)."""
    if snapshot.is_dir_synced:
        return _DIR_SYNC_MESSAGE
    if snapshot.is_dynamic:
        return "Dynamic Distribution Group membership cannot be changed directly."
    type_key = (snapshot.recipient_type_details or "").casefold().replace(" ", "")
    if type_key == _RECIPIENT_DYNAMIC:
        return "Dynamic Distribution Group membership cannot be changed directly."
    if type_key not in {_RECIPIENT_DISTRIBUTION, _RECIPIENT_MAIL_SECURITY}:
        return _UNSUPPORTED_TYPE_MESSAGE
    exchange_oid = snapshot.external_directory_object_id
    if exchange_oid and frozen_external_directory_object_id:
        if (
            exchange_oid.casefold()
            != frozen_external_directory_object_id.casefold()
        ):
            return _IDENTITY_MISMATCH_MESSAGE
    return None


def validate_exchange_group_for_removal(
    snapshot: ExchangeGroupSnapshot,
    *,
    frozen_graph_group_id: str,
    frozen_exchange_kind: ExchangeGroupKind,
) -> str | None:
    return validate_exchange_group_for_membership_change(
        snapshot,
        frozen_graph_group_id=frozen_graph_group_id,
        frozen_exchange_kind=frozen_exchange_kind,
    )


def _expected_recipient_type(kind: ExchangeGroupKind) -> str | None:
    if kind is ExchangeGroupKind.DISTRIBUTION:
        return _RECIPIENT_DISTRIBUTION
    if kind is ExchangeGroupKind.MAIL_ENABLED_SECURITY:
        return _RECIPIENT_MAIL_SECURITY
    return None
