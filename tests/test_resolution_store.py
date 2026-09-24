from datetime import datetime, timedelta
from pathlib import Path

from mono365.graph.models import LiveTargetResolution, ResolutionStatus
from mono365.graph.batch import BatchTargetValidator
from mono365.graph.store import LiveResolutionStore
from mono365.targets.models import TargetIdentity, TargetType
from mono365.targets.selection import TargetSelectionStore


TENANT_A = "11111111-1111-4111-8111-111111111111"
TENANT_B = "22222222-2222-4222-8222-222222222222"
NOW = datetime(2026, 9, 24, 10, 0)


def _target(identifier: str) -> TargetIdentity:
    return TargetIdentity(
        TargetType.USER,
        identifier,
        identifier,
        f"{identifier}@example.test",
        "Entra_Users_Properties",
        Path("/reports/users.csv"),
        NOW,
    )


def _resolution(target: TargetIdentity, tenant: str, status, at=NOW):
    return LiveTargetResolution(target, status, tenant, at)


def test_multiple_results_keep_target_order() -> None:
    first, second = _target("1"), _target("2")
    store = LiveResolutionStore()
    store.set_tenant(TENANT_A)

    store.put_many(
        (
            _resolution(first, TENANT_A, ResolutionStatus.VERIFIED),
            _resolution(second, TENANT_A, ResolutionStatus.PERMISSION_MISSING),
        )
    )

    assert tuple(item.target for item in store.snapshot()) == (first, second)


def test_new_validation_replaces_stale_result() -> None:
    target = _target("1")
    store = LiveResolutionStore()
    store.put(_resolution(target, TENANT_A, ResolutionStatus.NOT_FOUND))
    latest = _resolution(
        target,
        TENANT_A,
        ResolutionStatus.VERIFIED,
        NOW + timedelta(minutes=1),
    )

    store.put(latest)

    assert store.get(target) is latest
    assert len(store.snapshot()) == 1


def test_tenant_change_and_signout_clear_results_but_not_target_basket() -> None:
    target = _target("1")
    targets = TargetSelectionStore()
    targets.add(target)
    store = LiveResolutionStore()
    store.put(_resolution(target, TENANT_A, ResolutionStatus.VERIFIED))

    store.set_tenant(TENANT_B)

    assert store.snapshot() == ()
    assert targets.snapshot() == (target,)
    store.put(_resolution(target, TENANT_B, ResolutionStatus.VERIFIED))
    store.set_tenant(None)
    assert store.snapshot() == ()
    assert targets.count == 1


def test_batch_validation_preserves_target_order() -> None:
    first, second = _target("1"), _target("2")

    class Resolver:
        def resolve(self, target):
            return _resolution(target, TENANT_A, ResolutionStatus.VERIFIED)

    results = BatchTargetValidator(Resolver()).validate((first, second))

    assert tuple(result.target for result in results) == (first, second)
