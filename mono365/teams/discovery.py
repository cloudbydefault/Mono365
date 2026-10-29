"""Teams Checkpoint A destination discovery and diagnostics."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

from mono365.graph.errors import GraphPermissionError, GraphRequestError
from mono365.graph.models import GraphSession
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.teams.membership import (
    MemberVerificationStatus,
    is_one_on_one_chat,
    verify_one_to_one_test_members,
    verify_self_chat_members,
)
from mono365.teams.messaging import PaginatedCollectionResult, TeamsGraphClient, TeamsGraphUser
from mono365.teams.operator_identity import (
    TeamsOperatorIdentityError,
    operator_object_id_from_me_profile,
)


class TeamsDiscoveryDiagnostic(str, Enum):
    NONE = "none"
    NO_CHATS_RETURNED = "no_chats_returned"
    NO_QUALIFYING_SELF_CHAT = "no_qualifying_self_chat"
    NO_QUALIFYING_ONE_TO_ONE = "no_qualifying_one_to_one"
    INCOMPLETE_MEMBERSHIP_DATA = "incomplete_membership_data"
    PAGINATION_LIMIT_REACHED = "pagination_limit_reached"
    AUTHORIZATION_FAILURE = "authorization_failure"
    AMBIGUOUS_MATCH = "ambiguous_match"
    TEST_USER_NOT_FOUND = "test_user_not_found"
    TEST_USER_NOT_ELIGIBLE = "test_user_not_eligible"
    CONVERSATION_NOT_FOUND = "conversation_not_found"
    SESSION_MISMATCH = "session_mismatch"


class TeamsDestinationDiscoveryStatus(str, Enum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True, slots=True)
class TeamsDestinationDiscoveryResult:
    status: TeamsDestinationDiscoveryStatus
    diagnostic: TeamsDiscoveryDiagnostic
    destination: TeamsDestination | None
    detail: str
    chats_examined: int
    one_on_one_candidates: int = 0


SelfChatDiscoveryStatus = TeamsDestinationDiscoveryStatus
SelfChatDiscoveryResult = TeamsDestinationDiscoveryResult


def _operator_identity(
    client: TeamsGraphClient,
    session: GraphSession,
) -> tuple[str, str, str | None] | TeamsDestinationDiscoveryResult:
    operator = session.operator
    if operator is None:
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.UNSUPPORTED,
            diagnostic=TeamsDiscoveryDiagnostic.SESSION_MISMATCH,
            destination=None,
            detail="Signed-in operator identity is unavailable.",
            chats_examined=0,
        )
    profile = client.get_me_profile()
    try:
        operator_id = operator_object_id_from_me_profile(profile, session)
    except TeamsOperatorIdentityError as error:
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.UNSUPPORTED,
            diagnostic=TeamsDiscoveryDiagnostic.SESSION_MISMATCH,
            destination=None,
            detail=str(error),
            chats_examined=0,
        )
    operator_upn = str(
        profile.get("userPrincipalName") or operator.user_principal_name or ""
    ).strip()
    return operator_id, operator_upn, operator.display_name


def _authorization_detail(error: GraphRequestError) -> str:
    status = error.details.status
    if status == 403:
        return (
            "Microsoft Graph denied Teams chat access (HTTP 403). Confirm Teams "
            "licensing, optional Chat permissions, and delegated consent."
        )
    if status == 401:
        return "Microsoft Graph sign-in expired or is invalid (HTTP 401)."
    return "Microsoft Graph authorization failed for Teams chat discovery."


def _collect_operator_chats(
    client: TeamsGraphClient,
) -> PaginatedCollectionResult[dict[str, Any]] | TeamsDestinationDiscoveryResult:
    try:
        return client.list_operator_chats()
    except GraphPermissionError as error:
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.AUTHORIZATION_FAILURE,
            destination=None,
            detail=_authorization_detail(error),
            chats_examined=0,
        )
    except GraphRequestError as error:
        if error.details.status in {401, 403}:
            return TeamsDestinationDiscoveryResult(
                status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
                diagnostic=TeamsDiscoveryDiagnostic.AUTHORIZATION_FAILURE,
                destination=None,
                detail=_authorization_detail(error),
                chats_examined=0,
            )
        raise


def _scan_one_on_one_candidates(
    client: TeamsGraphClient,
    chats: tuple[Mapping[str, object], ...],
    *,
    operator_object_id: str,
    verify_members: Callable[[tuple[Mapping[str, object], ...]], object],
) -> tuple[list[str], int, int, bool, bool]:
    """Return verified chat ids, examined count, 1:1 candidate count, incomplete flag."""

    verified_ids: list[str] = []
    examined = 0
    one_on_one_candidates = 0
    saw_incomplete_membership = False
    pagination_limit_reached = False
    for chat in chats:
        if not isinstance(chat, Mapping):
            continue
        examined += 1
        if not is_one_on_one_chat(chat):
            continue
        one_on_one_candidates += 1
        chat_id = str(chat.get("id") or "").strip()
        if not chat_id:
            continue
        member_result = client.list_chat_members(chat_id)
        if not member_result.complete:
            pagination_limit_reached = True
            continue
        verification = verify_members(member_result.items)
        if verification.status is MemberVerificationStatus.INCOMPLETE:
            saw_incomplete_membership = True
            continue
        if verification.status is MemberVerificationStatus.VERIFIED:
            verified_ids.append(chat_id)
    return (
        verified_ids,
        examined,
        one_on_one_candidates,
        saw_incomplete_membership,
        pagination_limit_reached,
    )


def _finalize_self_chat_discovery(
    *,
    verified_ids: list[str],
    chats: tuple[Mapping[str, object], ...],
    listing_complete: bool,
    examined: int,
    one_on_one_candidates: int,
    saw_incomplete_membership: bool,
    pagination_limit_reached: bool,
    tenant_id: str,
    operator_object_id: str,
    operator_upn: str,
) -> TeamsDestinationDiscoveryResult:
    if not listing_complete or pagination_limit_reached:
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.PAGINATION_LIMIT_REACHED,
            destination=None,
            detail=(
                "Chat discovery reached the pagination safety limit before all "
                "membership could be verified. Verification cannot continue."
            ),
            chats_examined=examined,
            one_on_one_candidates=one_on_one_candidates,
        )
    if verified_ids:
        if len(verified_ids) > 1:
            return TeamsDestinationDiscoveryResult(
                status=TeamsDestinationDiscoveryStatus.UNSUPPORTED,
                diagnostic=TeamsDiscoveryDiagnostic.AMBIGUOUS_MATCH,
                destination=None,
                detail=(
                    "Multiple candidate self chats matched; Mono365 requires one "
                    "unambiguous destination."
                ),
                chats_examined=examined,
                one_on_one_candidates=one_on_one_candidates,
            )
        destination = TeamsDestination(
            kind=TeamsDestinationKind.OPERATOR_SELF_CHAT,
            chat_id=verified_ids[0],
            tenant_id=tenant_id,
            operator_object_id=operator_object_id,
            label="My Teams chat",
            verification_summary=(
                "Verified one-on-one self chat for the signed-in operator."
            ),
            peer_object_id=None,
            peer_user_principal_name=None,
            peer_display_name=None,
        )
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.NONE,
            destination=destination,
            detail=destination.verification_summary,
            chats_examined=examined,
            one_on_one_candidates=one_on_one_candidates,
        )
    if not chats:
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.NO_CHATS_RETURNED,
            destination=None,
            detail="Microsoft Graph returned no chats for the signed-in operator.",
            chats_examined=examined,
            one_on_one_candidates=one_on_one_candidates,
        )
    if saw_incomplete_membership:
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.INCOMPLETE_MEMBERSHIP_DATA,
            destination=None,
            detail=(
                "Chat membership from Microsoft Graph was incomplete or could not "
                "be verified authoritatively."
            ),
            chats_examined=examined,
            one_on_one_candidates=one_on_one_candidates,
        )
    if one_on_one_candidates == 0:
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.NO_QUALIFYING_SELF_CHAT,
            destination=None,
            detail=(
                "No qualifying one-on-one self chat was found among the chats "
                f"examined ({examined}). Teams self-chat may be unsupported here."
            ),
            chats_examined=examined,
            one_on_one_candidates=0,
        )
    return TeamsDestinationDiscoveryResult(
        status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
        diagnostic=TeamsDiscoveryDiagnostic.NO_QUALIFYING_SELF_CHAT,
        destination=None,
        detail=(
            "No verified self chat matched the signed-in operator after examining "
            f"{examined} chat(s) and {one_on_one_candidates} one-on-one candidate(s)."
        ),
        chats_examined=examined,
        one_on_one_candidates=one_on_one_candidates,
    )


def discover_operator_self_chat(
    client: TeamsGraphClient,
    session: GraphSession,
) -> TeamsDestinationDiscoveryResult:
    identity = _operator_identity(client, session)
    if isinstance(identity, TeamsDestinationDiscoveryResult):
        return identity
    operator_id, operator_upn, _display = identity
    chat_list = _collect_operator_chats(client)
    if isinstance(chat_list, TeamsDestinationDiscoveryResult):
        return chat_list
    chats = tuple(item for item in chat_list.items if isinstance(item, dict))

    def verify(members: tuple[Mapping[str, object], ...]):
        return verify_self_chat_members(members, operator_object_id=operator_id)

    (
        verified_ids,
        examined,
        one_on_one_candidates,
        saw_incomplete,
        pagination_hit,
    ) = _scan_one_on_one_candidates(
        client,
        chats,
        operator_object_id=operator_id,
        verify_members=verify,
    )
    return _finalize_self_chat_discovery(
        verified_ids=verified_ids,
        chats=chats,
        listing_complete=chat_list.complete,
        examined=examined,
        one_on_one_candidates=one_on_one_candidates,
        saw_incomplete_membership=saw_incomplete,
        pagination_limit_reached=pagination_hit or not chat_list.complete,
        tenant_id=session.tenant_id,
        operator_object_id=operator_id,
        operator_upn=operator_upn,
    )


def _test_user_eligible(user: TeamsGraphUser) -> bool:
    user_type = (user.user_type or "").casefold()
    if user_type == "guest":
        return False
    if user.external_user_state:
        return False
    return bool(user.id.strip())


def discover_test_user_one_to_one_chat(
    client: TeamsGraphClient,
    session: GraphSession,
    *,
    test_user_upn: str,
) -> TeamsDestinationDiscoveryResult:
    upn = test_user_upn.strip()
    if not upn:
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.TEST_USER_NOT_FOUND,
            destination=None,
            detail="Enter the exact user principal name of a test user in this tenant.",
            chats_examined=0,
        )
    identity = _operator_identity(client, session)
    if isinstance(identity, TeamsDestinationDiscoveryResult):
        return identity
    operator_id, operator_upn, operator_display = identity
    try:
        resolved = client.resolve_user_by_exact_upn(upn)
    except GraphPermissionError as error:
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.AUTHORIZATION_FAILURE,
            destination=None,
            detail=_authorization_detail(error),
            chats_examined=0,
        )
    except GraphRequestError as error:
        if error.details.status in {401, 403}:
            return TeamsDestinationDiscoveryResult(
                status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
                diagnostic=TeamsDiscoveryDiagnostic.AUTHORIZATION_FAILURE,
                destination=None,
                detail=_authorization_detail(error),
                chats_examined=0,
            )
        raise
    if resolved is None:
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.TEST_USER_NOT_FOUND,
            destination=None,
            detail=(
                "No user in this tenant matched that exact user principal name."
            ),
            chats_examined=0,
        )
    if len(resolved) > 1:
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.UNSUPPORTED,
            diagnostic=TeamsDiscoveryDiagnostic.AMBIGUOUS_MATCH,
            destination=None,
            detail="Multiple directory users matched the supplied UPN.",
            chats_examined=0,
        )
    test_user = resolved[0]
    if not _test_user_eligible(test_user):
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.TEST_USER_NOT_ELIGIBLE,
            destination=None,
            detail="The selected test user is a guest or external account and cannot be used.",
            chats_examined=0,
        )
    if test_user.id.casefold() == operator_id.casefold():
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.TEST_USER_NOT_ELIGIBLE,
            destination=None,
            detail="Choose a different test user than the signed-in operator.",
            chats_examined=0,
        )
    if test_user.user_principal_name.strip().casefold() != upn.casefold():
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.TEST_USER_NOT_FOUND,
            destination=None,
            detail="Directory user UPN does not exactly match the value entered.",
            chats_examined=0,
        )

    chat_list = _collect_operator_chats(client)
    if isinstance(chat_list, TeamsDestinationDiscoveryResult):
        return chat_list
    chats = tuple(item for item in chat_list.items if isinstance(item, dict))

    peer_id = test_user.id

    def verify(members: tuple[Mapping[str, object], ...]):
        return verify_one_to_one_test_members(
            members,
            operator_object_id=operator_id,
            peer_object_id=peer_id,
        )

    (
        verified_ids,
        examined,
        one_on_one_candidates,
        saw_incomplete,
        pagination_hit,
    ) = _scan_one_on_one_candidates(
        client,
        chats,
        operator_object_id=operator_id,
        verify_members=verify,
    )
    if not chat_list.complete or pagination_hit:
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.PAGINATION_LIMIT_REACHED,
            destination=None,
            detail=(
                "Chat discovery reached the pagination safety limit before the "
                "test conversation could be verified."
            ),
            chats_examined=examined,
            one_on_one_candidates=one_on_one_candidates,
        )
    if len(verified_ids) > 1:
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.UNSUPPORTED,
            diagnostic=TeamsDiscoveryDiagnostic.AMBIGUOUS_MATCH,
            destination=None,
            detail="Multiple one-on-one chats matched the operator and test user.",
            chats_examined=examined,
            one_on_one_candidates=one_on_one_candidates,
        )
    if len(verified_ids) == 1:
        destination = TeamsDestination(
            kind=TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE,
            chat_id=verified_ids[0],
            tenant_id=session.tenant_id,
            operator_object_id=operator_id,
            label="One verified test user (1:1 chat)",
            verification_summary=(
                "Verified one-on-one chat between the signed-in operator and "
                "the selected test user."
            ),
            peer_object_id=peer_id,
            peer_user_principal_name=test_user.user_principal_name,
            peer_display_name=test_user.display_name,
        )
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.NONE,
            destination=destination,
            detail=destination.verification_summary,
            chats_examined=examined,
            one_on_one_candidates=one_on_one_candidates,
        )
    if saw_incomplete:
        return TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.INCOMPLETE_MEMBERSHIP_DATA,
            destination=None,
            detail=(
                "Chat membership from Microsoft Graph was incomplete or could not "
                "be verified authoritatively."
            ),
            chats_examined=examined,
            one_on_one_candidates=one_on_one_candidates,
        )
    return TeamsDestinationDiscoveryResult(
        status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
        diagnostic=TeamsDiscoveryDiagnostic.CONVERSATION_NOT_FOUND,
        destination=None,
        detail=(
            "No existing one-on-one Teams conversation was found between you and "
            "the test user. Create the chat manually in Microsoft Teams, then "
            "verify again. Mono365 does not create Teams conversations in "
            "Checkpoint A."
        ),
        chats_examined=examined,
        one_on_one_candidates=one_on_one_candidates,
    )


def parse_chat_page(payload: Mapping[str, object]) -> tuple[tuple[dict[str, Any], ...], str | None]:
    from mono365.teams.messaging import parse_chat_page as _parse

    return _parse(payload)


def parse_member_page(
    payload: Mapping[str, object],
) -> tuple[tuple[dict[str, Any], ...], str | None]:
    from mono365.teams.messaging import parse_member_page as _parse

    return _parse(payload)

