import asyncio
from datetime import timedelta

import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from trippilot_booking.errors import HoldExpired, IdempotencyKeyReused, SeatsUnavailable
from trippilot_booking.holds import RedisSeatHolds

FLIGHT = "TP105-20270108"
TTL = timedelta(minutes=10)
SHORT_TTL = timedelta(milliseconds=100)


@pytest.fixture
def redis(infra: tuple[AsyncEngine, Redis]) -> Redis:
    return infra[1]


async def test_hold_is_all_or_nothing(redis: Redis) -> None:
    holds = RedisSeatHolds(redis, TTL)
    await holds.hold(FLIGHT, ["14B"], idempotency_key="key-1", fingerprint="a")

    with pytest.raises(SeatsUnavailable) as error:
        await holds.hold(FLIGHT, ["14A", "14B", "14C"], idempotency_key="key-2", fingerprint="b")

    assert error.value.seats == ["14B"]
    assert set(await holds.held_seats(FLIGHT, ["14A", "14B", "14C"])) == {"14B"}


async def test_retry_with_the_same_key_returns_the_same_hold(redis: Redis) -> None:
    holds = RedisSeatHolds(redis, TTL)

    first, first_replayed = await holds.hold(FLIGHT, ["14A"], idempotency_key="k1", fingerprint="a")
    again, replayed = await holds.hold(FLIGHT, ["14A"], idempotency_key="k1", fingerprint="a")

    assert (first_replayed, replayed) == (False, True)
    assert again == first


async def test_same_key_with_a_different_request_is_rejected(redis: Redis) -> None:
    holds = RedisSeatHolds(redis, TTL)
    await holds.hold(FLIGHT, ["14A"], idempotency_key="key-1", fingerprint="a")

    with pytest.raises(IdempotencyKeyReused):
        await holds.hold(FLIGHT, ["15A"], idempotency_key="key-1", fingerprint="b")


async def test_retry_after_release_reports_the_hold_is_gone(redis: Redis) -> None:
    holds = RedisSeatHolds(redis, TTL)
    hold, _ = await holds.hold(FLIGHT, ["14A"], idempotency_key="key-1", fingerprint="a")
    await holds.release(hold)

    with pytest.raises(HoldExpired):
        await holds.hold(FLIGHT, ["14A"], idempotency_key="key-1", fingerprint="a")


async def test_hold_expires_after_its_ttl(redis: Redis) -> None:
    holds = RedisSeatHolds(redis, SHORT_TTL)
    hold, _ = await holds.hold(FLIGHT, ["14A"], idempotency_key="key-1", fingerprint="a")

    await asyncio.sleep(0.3)

    assert await holds.get(hold.hold_id) is None
    assert await holds.held_seats(FLIGHT, ["14A"]) == {}


async def test_late_release_does_not_free_a_seat_someone_else_now_holds(redis: Redis) -> None:
    slow_user = RedisSeatHolds(redis, SHORT_TTL)
    expired, _ = await slow_user.hold(FLIGHT, ["14A"], idempotency_key="key-1", fingerprint="a")
    await asyncio.sleep(0.3)
    current, _ = await RedisSeatHolds(redis, TTL).hold(
        FLIGHT, ["14A"], idempotency_key="key-2", fingerprint="b"
    )

    await slow_user.release(expired)

    assert set(await slow_user.held_seats(FLIGHT, ["14A"])) == {"14A"}
    assert await slow_user.get(current.hold_id) == current
