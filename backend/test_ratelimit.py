"""The in-memory sliding-window limiter behind login, registration and password-reset limits."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.utils import ratelimit as rl


@pytest.fixture()
def clock(monkeypatch):
    now = {"t": 1_000_000.0}
    monkeypatch.setattr(rl, "time", SimpleNamespace(time=lambda: now["t"]))
    rl._hits.clear()
    yield now
    rl._hits.clear()


def test_allows_up_to_the_limit_then_blocks_with_retry_after(clock):
    for _ in range(3):
        rl.check_and_record("k", 3, 60)
    with pytest.raises(HTTPException) as e:
        rl.check_and_record("k", 3, 60)
    assert e.value.status_code == 429
    assert int(e.value.headers["Retry-After"]) >= 1


def test_window_slides_and_allows_again(clock):
    for _ in range(3):
        rl.check_and_record("k", 3, 60)
    assert rl.retry_after("k", 3, 60) > 0
    clock["t"] += 61
    assert rl.retry_after("k", 3, 60) == 0
    rl.check_and_record("k", 3, 60)


def test_keys_are_independent(clock):
    for _ in range(3):
        rl.check_and_record("a", 3, 60)
    rl.check_and_record("b", 3, 60)            # another key is not affected


def test_retry_after_does_not_record(clock):
    for _ in range(10):
        assert rl.retry_after("k", 3, 60) == 0


def test_reset_clears_the_counter(clock):
    for _ in range(3):
        rl.record("k")
    assert rl.retry_after("k", 3, 60) > 0
    rl.reset("k")
    assert rl.retry_after("k", 3, 60) == 0


def test_retry_after_counts_down_to_the_oldest_hit(clock):
    rl.record("k")
    clock["t"] += 30
    rl.record("k")
    wait = rl.retry_after("k", 2, 60)
    assert 30 <= wait <= 32                     # the oldest hit leaves the window in 30 s
