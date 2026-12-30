import asyncio

from trippilot_common.contracts import (
    AuthorizePayment,
    CapturePayment,
    Message,
    VoidPayment,
    to_event,
)
from trippilot_payment.module import DECLINED_TOKEN


async def send(payment, *messages: Message) -> None:
    for message in messages:
        await payment.bus.publish(message.topic, to_event(message))
    await asyncio.wait_for(payment.bus.wait_until_idle(), timeout=5)


def authorize(booking_id: str = "b-1", token: str = "tok_visa") -> AuthorizePayment:
    return AuthorizePayment(booking_id=booking_id, amount_inr=4400, payment_token=token)


async def status(payment, booking_id: str = "b-1") -> str:
    return (await payment.client.get(f"/payments/{booking_id}")).json()["status"]


def reply_types(payment) -> list[str]:
    return [event.type for event in payment.replies]


async def test_authorize_blocks_the_money(payment) -> None:
    await send(payment, authorize())

    assert reply_types(payment) == ["PaymentAuthorized"]
    body = (await payment.client.get("/payments/b-1")).json()
    assert (body["status"], body["amount_inr"]) == ("AUTHORIZED", 4400)


async def test_the_decline_test_token_is_declined(payment) -> None:
    await send(payment, authorize(token=DECLINED_TOKEN))

    assert reply_types(payment) == ["PaymentDeclined"]
    assert payment.replies[0].payload["reason"] == "card declined"
    assert await status(payment) == "DECLINED"


async def test_a_repeated_command_gets_the_same_answer(start_payment) -> None:
    payment = await start_payment(decline_rate=0.5, seed=1)

    await send(payment, *[authorize()] * 5)

    assert len(payment.replies) == 5
    assert len(set(reply_types(payment))) == 1


async def test_capture_takes_the_money_once_even_if_repeated(payment) -> None:
    await send(payment, authorize(), CapturePayment(booking_id="b-1"))
    await send(payment, CapturePayment(booking_id="b-1"))

    assert reply_types(payment) == ["PaymentAuthorized", "PaymentCaptured", "PaymentCaptured"]
    assert await status(payment) == "CAPTURED"


async def test_void_releases_the_blocked_money(payment) -> None:
    await send(payment, authorize(), VoidPayment(booking_id="b-1"))

    assert reply_types(payment) == ["PaymentAuthorized", "PaymentVoided"]
    assert await status(payment) == "VOIDED"


async def test_capturing_a_voided_payment_goes_to_the_dead_letter_topic(payment) -> None:
    await send(
        payment, authorize(), VoidPayment(booking_id="b-1"), CapturePayment(booking_id="b-1")
    )

    assert [event.type for event in payment.dead_letters] == ["CapturePayment"]
    assert await status(payment) == "VOIDED"


async def test_unknown_payment_returns_404(payment) -> None:
    assert (await payment.client.get("/payments/nope")).status_code == 404
