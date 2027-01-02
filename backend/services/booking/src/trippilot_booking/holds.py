"""Seat holds in Redis: short-lived, atomic and all-or-none. PostgreSQL stays the source of truth.

The same Lua scripts run on real Redis (full mode) and on fakeredis (local mode).
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from redis.asyncio import Redis

from trippilot_booking.errors import HoldExpired, IdempotencyKeyReused, SeatsUnavailable

# Redis runs a script without interleaving other commands, so "check every seat is free, then
# hold them all" is atomic: of two users racing for a seat, exactly one gets it.
_HOLD = """
-- KEYS[1] idempotency key, KEYS[2] hold, KEYS[3..] seats
-- ARGV[1] hold id, ARGV[2] ttl in ms, ARGV[3] request fingerprint, ARGV[4] hold as JSON
local previous = redis.call('GET', KEYS[1])
if previous then
  return {'replay', previous}
end
local taken = {'taken'}
for i = 3, #KEYS do
  if redis.call('EXISTS', KEYS[i]) == 1 then
    taken[#taken + 1] = KEYS[i]
  end
end
if #taken > 1 then
  return taken
end
for i = 3, #KEYS do
  redis.call('SET', KEYS[i], ARGV[1], 'PX', ARGV[2])
end
redis.call('SET', KEYS[2], ARGV[4], 'PX', ARGV[2])
redis.call('SET', KEYS[1], ARGV[3] .. ' ' .. ARGV[1], 'PX', ARGV[2])
return {'ok'}
"""

# Deletes only the seats this hold still owns: after its TTL ran out, someone else may hold them.
_RELEASE = """
-- KEYS[1] hold, KEYS[2..] seats; ARGV[1] hold id
for i = 2, #KEYS do
  if redis.call('GET', KEYS[i]) == ARGV[1] then
    redis.call('DEL', KEYS[i])
  end
end
return redis.call('DEL', KEYS[1])
"""


@dataclass(frozen=True)
class Hold:
    hold_id: str
    flight_id: str
    seats: tuple[str, ...]
    expires_at: datetime


def _seat_key(flight_id: str, seat_no: str) -> str:
    return f"seat:{flight_id}:{seat_no}"


def _hold_key(hold_id: str) -> str:
    return f"hold:{hold_id}"


class RedisSeatHolds:
    def __init__(self, redis: Redis, ttl: timedelta) -> None:
        self._redis = redis
        self._ttl = ttl
        self._hold_script = redis.register_script(_HOLD)
        self._release_script = redis.register_script(_RELEASE)

    async def hold(
        self, flight_id: str, seats: Sequence[str], *, idempotency_key: str, fingerprint: str
    ) -> tuple[Hold, bool]:
        """Hold every seat or none. Returns the hold and whether it replays an earlier call."""
        hold = Hold(
            hold_id=uuid4().hex,
            flight_id=flight_id,
            seats=tuple(sorted(seats)),
            expires_at=datetime.now(UTC) + self._ttl,
        )
        keys = [
            f"idem:hold:{idempotency_key}",
            _hold_key(hold.hold_id),
            *(_seat_key(flight_id, seat) for seat in hold.seats),
        ]
        args = [hold.hold_id, int(self._ttl.total_seconds() * 1000), fingerprint, _encode(hold)]
        outcome, *rest = await self._hold_script(keys=keys, args=args)

        if outcome == "ok":
            return hold, False
        if outcome == "taken":
            raise SeatsUnavailable(key.rsplit(":", 1)[1] for key in rest)
        previous_fingerprint, previous_id = rest[0].split(" ")
        if previous_fingerprint != fingerprint:
            raise IdempotencyKeyReused()
        previous = await self.get(previous_id)
        if previous is None:
            raise HoldExpired("the hold for this Idempotency-Key has expired or been released")
        return previous, True

    async def get(self, hold_id: str) -> Hold | None:
        raw = await self._redis.get(_hold_key(hold_id))
        return _decode(raw) if raw else None

    async def release(self, hold: Hold) -> None:
        keys = [_hold_key(hold.hold_id), *(_seat_key(hold.flight_id, s) for s in hold.seats)]
        await self._release_script(keys=keys, args=[hold.hold_id])

    async def held_seats(self, flight_id: str, seats: Sequence[str]) -> dict[str, datetime]:
        """The held ones among ``seats``, each with the time its hold ends."""
        keys = [_seat_key(flight_id, seat) for seat in seats]
        values = await self._redis.mget(keys)
        held = [
            (seat, key) for seat, key, holder in zip(seats, keys, values, strict=True) if holder
        ]
        if not held:
            return {}
        async with self._redis.pipeline(transaction=False) as pipe:
            for _, key in held:
                pipe.pttl(key)
            ttls = await pipe.execute()
        now = datetime.now(UTC)
        return {
            seat: now + timedelta(milliseconds=ttl)
            for (seat, _), ttl in zip(held, ttls, strict=True)
            if ttl > 0  # -2: it expired between the two reads
        }


def _encode(hold: Hold) -> str:
    return json.dumps(
        {
            "hold_id": hold.hold_id,
            "flight_id": hold.flight_id,
            "seats": hold.seats,
            "expires_at": hold.expires_at.isoformat(),
        }
    )


def _decode(raw: str) -> Hold:
    data = json.loads(raw)
    return Hold(
        hold_id=data["hold_id"],
        flight_id=data["flight_id"],
        seats=tuple(data["seats"]),
        expires_at=datetime.fromisoformat(data["expires_at"]),
    )
