from __future__ import annotations

import uuid

import httpx
import pytest

from app.conversation.contact_policy import needs_contact_review
from app.conversation.contact_review import hold_for_review, pending_review, review_queue
from app.conversation.orchestrator import ConversationOrchestrator
from app.conversation.tools import is_phone_dnc, register_dnc_opt_out
from app.core.security import AuthPrincipal, Role, create_access_token
from app.db import session
from app.observability.latency import TurnLatency
from main import app

PHONE = "+12025550117"


@pytest.mark.parametrize(
    "message",
    [
        "I wish to revoke any authorization for these telephone calls.",
        "I do not want anyone to phone me in the future.",
        "मेरे नम्बर पर आगे से फोन बिल्कुल मत करना।",
    ],
)
async def test_unresolved_contact_preference_is_not_permanent_dnc(message: str) -> None:
    assert needs_contact_review(message)
    turn = await ConversationOrchestrator.process_turn(
        "CA-human-review",
        0,
        message,
        "en",
        [],
        "help",
        TurnLatency("CA-human-review", 0),
        phone_number=PHONE,
    )
    assert turn.should_end_call and not turn.dnc_opt_out and "paused" in turn.response
    assert await pending_review(PHONE) and not await is_phone_dnc(PHONE)


@pytest.mark.parametrize(
    "message",
    [
        "Please don't call me tomorrow.",
        "Remove my email from your mailing list.",
        "Don't stop calling.",
        "Please call me at noon.",
        "कृपया कल फोन मत करना।",
    ],
)
def test_no_broad_review_on_clear_temporal_other_channel_or_negation(message: str) -> None:
    assert not needs_contact_review(message)


async def test_review_survives_restart_blocks_dial_and_requires_admin_evidence() -> None:
    from app.core.config import settings

    def auth(role: Role) -> dict[str, str]:
        return {
            "Authorization": "Bearer "
            + create_access_token(AuthPrincipal(role.value, role.value, role))
        }

    assert await hold_for_review(PHONE, "CA-1", 4)
    assert await hold_for_review(PHONE, "CA-1", 4)  # idempotent
    assert await hold_for_review(PHONE, "CA-2", 1)
    await session.close_db()
    await session.init_db(settings.DATABASE_URL)
    assert await pending_review(PHONE)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http:
        dial = await http.post(
            "/api/v1/calls/initiate", headers=auth(Role.OPERATOR), json={"phone_number": PHONE}
        )
        assert dial.status_code == 409 and "review" in dial.json()["detail"]
        listing = await http.get("/api/v1/contact-reviews", headers=auth(Role.ADMIN))
        assert listing.status_code == 200 and len(listing.json()) == 2 and PHONE not in listing.text
        assert {(r["call_sid"], r["turn_index"]) for r in listing.json()} == {
            ("CA-1", 4),
            ("CA-2", 1),
        }
        first, second = (r["review_id"] for r in listing.json())
        path = f"/api/v1/contact-reviews/{first}/release"
        data = {"evidence_ref": "manual-case-101"}
        assert (await http.post(path, headers=auth(Role.OPERATOR), json=data)).status_code == 403
        assert (await http.post(path, headers=auth(Role.ADMIN), json={})).status_code == 422
        assert (await http.post(path, headers=auth(Role.ADMIN), json=data)).status_code == 200
        assert (await http.post(path, headers=auth(Role.ADMIN), json=data)).status_code == 404
        assert await pending_review(PHONE)
        assert (await register_dnc_opt_out(PHONE))["persisted"] is True
        assert (
            await http.post(
                f"/api/v1/contact-reviews/{second}/release", headers=auth(Role.ADMIN), json=data
            )
        ).status_code == 200
        assert not await pending_review(PHONE) and await is_phone_dnc(PHONE)
        assert (
            await http.post(
                "/api/v1/calls/initiate", headers=auth(Role.OPERATOR), json={"phone_number": PHONE}
            )
        ).status_code == 409
    assert await review_queue(2) == []


async def test_review_failure_never_announced_as_held(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session, "AsyncSessionLocal", None)
    assert not await hold_for_review(PHONE, "CA-err", 0)
    turn = await ConversationOrchestrator.process_turn(
        str(uuid.uuid4()),
        0,
        "I wish to revoke permission for those calls.",
        "en",
        [],
        "help",
        TurnLatency("CA-err", 0),
        phone_number=PHONE,
    )
    assert not turn.dnc_opt_out and "can't confirm" in turn.response
