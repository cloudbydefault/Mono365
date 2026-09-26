"""Polling and Retry-After helpers for v0.8 offboarding."""

from mono365.actions.offboarding_poll import clamp_retry_after_seconds, poll_until


def test_poll_until_success_immediately() -> None:
    sleeps: list[float] = []
    assert poll_until(lambda: True, sleep=sleeps.append, clock=lambda: 0.0, timeout_s=60) is True
    assert sleeps == []


def test_poll_until_success_after_n_polls() -> None:
    clock = {"t": 0.0}
    sleeps: list[float] = []

    def tick(seconds: float) -> None:
        sleeps.append(seconds)
        clock["t"] += seconds

    attempts = {"n": 0}

    def predicate() -> bool:
        attempts["n"] += 1
        return attempts["n"] >= 3

    assert poll_until(predicate, timeout_s=60, interval_s=3, sleep=tick, clock=lambda: clock["t"])
    assert sleeps == [3.0, 3.0]


def test_poll_until_timeout_bounded_attempts() -> None:
    clock = {"t": 0.0}
    sleeps: list[float] = []

    def tick(seconds: float) -> None:
        sleeps.append(seconds)
        clock["t"] += seconds

    assert poll_until(lambda: False, timeout_s=9, interval_s=3, sleep=tick, clock=lambda: clock["t"]) is False
    assert sleeps == [3.0, 3.0, 3.0]


def test_poll_until_uses_initial_delay() -> None:
    sleeps: list[float] = []
    poll_until(lambda: True, sleep=sleeps.append, clock=lambda: 0.0, initial_delay_s=5)
    assert sleeps == [5.0]


def test_default_poll_uses_real_sleep_not_noop() -> None:
    import inspect
    import time

    from mono365.actions.offboarding_poll import poll_until as poll_fn

    sig = inspect.signature(poll_fn)
    assert sig.parameters["sleep"].default is time.sleep


def test_clamp_retry_after_bounds() -> None:
    assert clamp_retry_after_seconds(None) == 3.0
    assert clamp_retry_after_seconds(0.5) == 1.0
    assert clamp_retry_after_seconds(100) == 30.0
    assert clamp_retry_after_seconds(10) == 10.0


def test_poll_total_budget_includes_initial_delay() -> None:
    clock = {"t": 0.0}
    sleeps: list[float] = []

    def tick(seconds: float) -> None:
        sleeps.append(seconds)
        clock["t"] += seconds

    assert poll_until(
        lambda: False,
        timeout_s=60,
        interval_s=3,
        initial_delay_s=30,
        sleep=tick,
        clock=lambda: clock["t"],
    ) is False
    assert sum(sleeps) <= 60.0 + 1e-9
    assert sleeps[0] == 30.0


def test_poll_retry_after_30_leaves_about_30_for_polling() -> None:
    clock = {"t": 0.0}
    sleeps: list[float] = []

    def tick(seconds: float) -> None:
        sleeps.append(seconds)
        clock["t"] += seconds

    poll_until(
        lambda: False,
        timeout_s=60,
        interval_s=3,
        initial_delay_s=30,
        sleep=tick,
        clock=lambda: clock["t"],
    )
    assert clock["t"] <= 60.0 + 1e-9
    assert len(sleeps) >= 2


def test_poll_initial_delay_clamped_to_total_timeout() -> None:
    clock = {"t": 0.0}
    sleeps: list[float] = []

    def tick(seconds: float) -> None:
        sleeps.append(seconds)
        clock["t"] += seconds

    poll_until(
        lambda: False,
        timeout_s=10,
        interval_s=3,
        initial_delay_s=30,
        sleep=tick,
        clock=lambda: clock["t"],
    )
    assert sum(sleeps) <= 10.0 + 1e-9
    assert sleeps[0] == 10.0
