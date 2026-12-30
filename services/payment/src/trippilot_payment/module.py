"""Mock payment provider: authorize (block the money), capture (take it), void (release it).

No outbox: each command's outcome is saved first and the reply sent after. If the process dies
in between, the command is delivered again and the saved outcome is sent again.
"""

import random
from datetime import UTC, datetime
from enum import StrEnum

from fastapi import APIRouter, FastAPI, HTTPException
from pydantic import BaseModel
from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from trippilot_common.contracts import (
    PAYMENT_COMMANDS,
    AuthorizePayment,
    CapturePayment,
    Message,
    PaymentAuthorized,
    PaymentCaptured,
    PaymentDeclined,
    PaymentVoided,
    VoidPayment,
    parse,
    to_event,
)
from trippilot_common.db import UTCDateTime, read_only
from trippilot_common.events import Event, EventBus

# Like a payment provider's test card that is always declined.
DECLINED_TOKEN = "tok_chargeDeclined"


class PaymentStatus(StrEnum):
    AUTHORIZED = "AUTHORIZED"
    DECLINED = "DECLINED"
    CAPTURED = "CAPTURED"
    VOIDED = "VOIDED"


class Base(DeclarativeBase):
    pass


class Payment(Base):
    """One payment per booking, so a repeated command finds the earlier outcome."""

    __tablename__ = "payments"

    booking_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    amount_inr: Mapped[int]
    status: Mapped[PaymentStatus] = mapped_column(String(16))
    decline_reason: Mapped[str | None] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


class PaymentOut(BaseModel):
    booking_id: str
    amount_inr: int
    status: PaymentStatus
    decline_reason: str | None


class PaymentModule:
    name = "payment"

    def __init__(
        self, engine: AsyncEngine, *, decline_rate: float = 0.0, rng: random.Random | None = None
    ) -> None:
        self._engine = engine
        self._sessions = async_sessionmaker(engine, expire_on_commit=False)
        self._readers = async_sessionmaker(read_only(engine), expire_on_commit=False)
        self._decline_rate = decline_rate
        self._random = rng or random.Random()
        self._bus: EventBus | None = None

    def register(self, app: FastAPI, bus: EventBus) -> None:
        bus.subscribe(PAYMENT_COMMANDS, self.name, self.handle)
        app.include_router(self._router())
        self._bus = bus

    async def start(self) -> None:
        async with self._engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    async def stop(self) -> None:
        pass

    async def handle(self, event: Event) -> None:
        async with self._sessions.begin() as session:
            reply = await self._apply(session, parse(event))
        if reply is not None and self._bus is not None:
            await self._bus.publish(reply.topic, to_event(reply))

    async def _apply(self, session: AsyncSession, message: Message | None) -> Message | None:
        match message:
            case AuthorizePayment(booking_id=booking_id, amount_inr=amount, payment_token=token):
                payment = await session.get(Payment, booking_id)
                if payment is None:
                    declined = token == DECLINED_TOKEN or self._random.random() < self._decline_rate
                    payment = Payment(
                        booking_id=booking_id,
                        amount_inr=amount,
                        status=PaymentStatus.DECLINED if declined else PaymentStatus.AUTHORIZED,
                        decline_reason="card declined" if declined else None,
                        updated_at=datetime.now(UTC),
                    )
                    session.add(payment)
                if payment.status == PaymentStatus.DECLINED:
                    return PaymentDeclined(booking_id=booking_id, reason=payment.decline_reason)
                return PaymentAuthorized(booking_id=booking_id)
            case CapturePayment(booking_id=booking_id):
                await _move(session, booking_id, PaymentStatus.CAPTURED)
                return PaymentCaptured(booking_id=booking_id)
            case VoidPayment(booking_id=booking_id):
                await _move(session, booking_id, PaymentStatus.VOIDED)
                return PaymentVoided(booking_id=booking_id)
        return None

    def _router(self) -> APIRouter:
        router = APIRouter(tags=["payment"])

        @router.get("/payments/{booking_id}")
        async def get_payment(booking_id: str) -> PaymentOut:
            async with self._readers() as session:
                payment = await session.get(Payment, booking_id)
            if payment is None:
                raise HTTPException(404, f"no payment for booking {booking_id}")
            return PaymentOut(
                booking_id=payment.booking_id,
                amount_inr=payment.amount_inr,
                status=payment.status,
                decline_reason=payment.decline_reason,
            )

        return router


async def _move(session: AsyncSession, booking_id: str, new: PaymentStatus) -> None:
    """Capture or void an authorized payment. Doing it again is a no-op."""
    payment = await session.get(Payment, booking_id)
    current = payment.status if payment else None
    if payment is None or current not in (PaymentStatus.AUTHORIZED, new):
        # Never expected from the saga: fail, so the command ends up in the dead-letter topic.
        raise ValueError(f"cannot change payment {booking_id} from {current} to {new}")
    payment.status = new
    payment.updated_at = datetime.now(UTC)
