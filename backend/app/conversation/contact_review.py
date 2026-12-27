"""Durable, reviewable outbound holds; deliberately independent of permanent DNC."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.conversation.contact_permission import lock_contact
from app.core.errors import DB_ERRORS, DNCCheckUnavailableError, record_dependency_failure
from app.db import session
from app.models.call import ContactReview


def _unavailable(op: str) -> DNCCheckUnavailableError:
    record_dependency_failure("contact_review", op)
    return DNCCheckUnavailableError(op)


async def pending_review(phone: str) -> bool:
    if session.AsyncSessionLocal is None:
        raise _unavailable("read")
    try:
        async with session.AsyncSessionLocal() as db:
            return (
                await db.scalar(
                    select(ContactReview.id)
                    .where(ContactReview.phone == phone, ContactReview.resolved_at.is_(None))
                    .limit(1)
                )
                is not None
            )
    except DB_ERRORS as exc:
        raise _unavailable("read") from exc


async def hold_for_review(phone: str, call_sid: str, turn_index: int) -> bool:
    if (
        not phone
        or not 1 <= len(call_sid) <= 50
        or turn_index < 0
        or session.AsyncSessionLocal is None
    ):
        return False
    key = uuid.uuid5(uuid.NAMESPACE_URL, f"voice:contact-review:{call_sid}:{turn_index}")
    try:
        async with session.AsyncSessionLocal() as db:
            state = await lock_contact(db, phone)
            state.last_contact_ref = "review:" + str(key)
            state.last_contact_at = int(time.time())
            db.add(ContactReview(id=key, phone=phone, call_sid=call_sid, turn_index=turn_index))
            try:
                await db.commit()
            except IntegrityError:
                await db.rollback()
                same = await db.get(ContactReview, key)
                if same is None or same.phone != phone or same.resolved_at is not None:
                    return False
            return True
    except DB_ERRORS:
        record_dependency_failure("contact_review", "hold")
        return False


async def review_queue(limit: int) -> list[dict[str, str | int | None]]:
    if session.AsyncSessionLocal is None:
        raise _unavailable("list")
    try:
        async with session.AsyncSessionLocal() as db:
            records = await db.scalars(
                select(ContactReview)
                .where(ContactReview.resolved_at.is_(None))
                .order_by(ContactReview.created_at, ContactReview.id)
                .limit(limit)
            )
            return [
                {
                    "review_id": str(r.id),
                    "call_sid": r.call_sid,
                    "turn_index": r.turn_index,
                    "phone_last_four": r.phone[-4:],
                    "created_at": r.created_at.isoformat(),
                }
                for r in records
            ]
    except DB_ERRORS as exc:
        raise _unavailable("list") from exc


async def release_review(key: uuid.UUID, reviewer: str, evidence_ref: str) -> bool:
    """Release just this decision; other holds or a permanent DNC remain effective."""
    if session.AsyncSessionLocal is None:
        raise _unavailable("resolve")
    try:
        async with session.AsyncSessionLocal() as db:
            review = await db.get(ContactReview, key)
            if review is None:
                return False
            await lock_contact(db, review.phone)
            result = await db.scalar(
                update(ContactReview)
                .where(ContactReview.id == key, ContactReview.resolved_at.is_(None))
                .values(
                    resolved_at=datetime.now(UTC), resolved_by=reviewer, evidence_ref=evidence_ref
                )
                .returning(ContactReview.id)
            )
            await db.commit()
            return result is not None
    except DB_ERRORS as exc:
        raise _unavailable("resolve") from exc
