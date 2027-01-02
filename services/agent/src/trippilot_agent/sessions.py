"""Chat sessions and booking proposals, kept in this process's memory.

A restart forgets them, and several agent instances would need a shared store (Redis). Bookings
stay safe either way: confirming uses the proposal id as the booking's Idempotency-Key.
"""

import asyncio
import secrets
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass
class HeldSeats:
    hold_id: str
    flight_id: str
    seats: list[str]
    total_inr: int
    expires_at: datetime


@dataclass
class Proposal:
    """A booking the agent suggested. Only the traveller's confirmation turns it into a booking."""

    proposal_id: str
    session_id: str
    hold_id: str
    flight_id: str
    seats: list[str]
    passenger_name: str
    total_inr: int
    expires_at: datetime
    booking_id: str | None = None

    @property
    def open(self) -> bool:
        return self.booking_id is None and datetime.now(UTC) < self.expires_at


@dataclass
class Session:
    session_id: str
    budget_inr: int | None = None
    messages: list[dict[str, Any]] = field(default_factory=list)
    holds: dict[str, HeldSeats] = field(default_factory=dict)
    proposals: dict[str, Proposal] = field(default_factory=dict)
    retrieved: dict[str, str] = field(default_factory=dict)  # fare-rule chunk id -> citation
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def active_holds(self) -> list[HeldSeats]:
        now = datetime.now(UTC)
        for hold_id in [h.hold_id for h in self.holds.values() if h.expires_at <= now]:
            del self.holds[hold_id]
        return list(self.holds.values())


class Sessions:
    def __init__(self, limit: int = 1000) -> None:
        self._sessions: OrderedDict[str, Session] = OrderedDict()
        self._proposals: dict[str, Proposal] = {}
        self._limit = limit

    def create(self) -> Session:
        session = Session(session_id=secrets.token_urlsafe(16))
        self._sessions[session.session_id] = session
        while len(self._sessions) > self._limit:
            _, oldest = self._sessions.popitem(last=False)
            for proposal_id in oldest.proposals:
                self._proposals.pop(proposal_id, None)
        return session

    def get(self, session_id: str) -> Session | None:
        session = self._sessions.get(session_id)
        if session is not None:
            self._sessions.move_to_end(session_id)
        return session

    def add_proposal(self, session: Session, proposal: Proposal) -> None:
        self.drop_proposals(session, proposal.hold_id)
        session.proposals[proposal.proposal_id] = proposal
        self._proposals[proposal.proposal_id] = proposal

    def drop_proposals(self, session: Session, hold_id: str) -> None:
        for old in [p for p in session.proposals.values() if p.hold_id == hold_id]:
            del session.proposals[old.proposal_id]
            self._proposals.pop(old.proposal_id, None)

    def proposal(self, proposal_id: str) -> tuple[Session, Proposal] | None:
        proposal = self._proposals.get(proposal_id)
        if proposal is None or (session := self._sessions.get(proposal.session_id)) is None:
            return None
        return session, proposal
