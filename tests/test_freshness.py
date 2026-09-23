from datetime import datetime, timedelta, timezone

import pytest

from mono365.reports.models import FreshnessPolicy, FreshnessState


NOW = datetime(2026, 9, 23, 12, 0, 0)


@pytest.mark.parametrize(
    ("age", "expected"),
    (
        (timedelta(0), FreshnessState.FRESH),
        (timedelta(hours=24), FreshnessState.FRESH),
        (timedelta(hours=24, seconds=1), FreshnessState.AGING),
        (timedelta(hours=72), FreshnessState.AGING),
        (timedelta(hours=72, seconds=1), FreshnessState.STALE),
    ),
)
def test_freshness_boundaries(
    age: timedelta,
    expected: FreshnessState,
) -> None:
    result = FreshnessPolicy().classify(NOW - age, now=NOW)

    assert result is expected


def test_freshness_without_snapshot_is_no_data() -> None:
    assert (
        FreshnessPolicy().classify(None, now=NOW)
        is FreshnessState.NO_DATA
    )


def test_timezone_aware_reference_is_compared_as_local_wall_time() -> None:
    local_reference = NOW.astimezone()
    captured = local_reference.replace(tzinfo=None) - timedelta(hours=24)

    result = FreshnessPolicy().classify(captured, now=local_reference)

    assert result is FreshnessState.FRESH


def test_timezone_aware_capture_is_normalized() -> None:
    reference = datetime(2026, 9, 23, 12, 0, tzinfo=timezone.utc)
    capture = reference - timedelta(hours=25)

    result = FreshnessPolicy().classify(capture, now=reference)

    assert result is FreshnessState.AGING
