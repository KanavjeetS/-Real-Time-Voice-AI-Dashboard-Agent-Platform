"""Explicit conversation tool-call handlers (callback booking, DNC opt-out, CRM, warm transfer)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

import structlog

from app.core.config import settings
from app.core.errors import (
    DB_ERRORS,
    CRMUnavailableError,
    DNCCheckUnavailableError,
    record_dependency_failure,
)
from app.core.security import escape_xml_attr
from app.services.providers_offline import OfflineTwilio

log = structlog.get_logger()

# In-memory fallback stores for non-DB / unit test execution
_dnc_memory_cache: dict[str, dict[str, Any]] = {}
_callback_memory_cache: list[dict[str, Any]] = []


def clear_tool_caches() -> None:
    """Clear in-memory fallback caches (used in tests)."""
    _dnc_memory_cache.clear()
    _callback_memory_cache.clear()


def _log_db_failure(dependency: str, operation: str, exc: BaseException) -> None:
    record_dependency_failure(dependency, operation)
    log.error(
        f"{dependency}.operation_failed",
        operation=operation,
        error_type=type(exc).__name__,
        error=str(exc),
    )


def _phone_variants(phone: str) -> list[str]:
    cleaned = (phone or "").strip()
    digits = "".join(ch for ch in cleaned if ch.isdigit())
    variants = {cleaned}
    if digits:
        variants.add(digits)
        variants.add(f"+{digits}")
        if digits.startswith("91") and len(digits) == 12:
            variants.add(digits[2:])
    return [v for v in variants if v]


async def is_phone_dnc(phone: str) -> bool:
    """Check whether ``phone`` is on the DNC opt-out registry.

    Fails closed: when the registry database cannot be read, this raises
    :class:`DNCCheckUnavailableError` instead of answering ``False``, because dialing a
    number we could not check is a compliance violation, not a degraded mode.
    """
    variants = _phone_variants(phone)
    if any(v in _dnc_memory_cache for v in variants):
        return True

    if not settings.db_configured:
        return False

    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.call import DNCEntry

    if AsyncSessionLocal is None:
        return False

    try:
        async with AsyncSessionLocal() as db:
            found = await db.scalar(select(DNCEntry).where(DNCEntry.phone.in_(variants)).limit(1))
    except DB_ERRORS as exc:
        _log_db_failure("dnc", "is_phone_dnc", exc)
        raise DNCCheckUnavailableError("is_phone_dnc", exc) from exc
    return found is not None


async def register_dnc_opt_out(
    phone: str,
    *,
    reason: str = "caller_opt_out",
    source: str = "opt_out_call",
    created_by: str | None = None,
) -> dict[str, Any]:
    """Add ``phone`` to the DNC opt-out registry in DB and memory cache."""
    cleaned = (phone or "").strip()
    if not cleaned:
        return {"phone": "", "registered": False}

    record = {
        "id": str(uuid.uuid4()),
        "phone": cleaned,
        "reason": reason,
        "source": source,
        "created_by": created_by,
        "created_at": datetime.now(UTC).isoformat(),
    }
    # The process-local cache is written first so this process honours the opt-out even if
    # the database write below fails.
    _dnc_memory_cache[cleaned] = record
    # None = no database in use; False = database write failed; True = durably stored.
    persisted: bool | None = None

    from app.db.session import AsyncSessionLocal

    if settings.db_configured and AsyncSessionLocal is not None:
        persisted = False
        from sqlalchemy import select

        from app.models.call import DNCEntry

        try:
            async with AsyncSessionLocal() as db:
                existing = await db.scalar(
                    select(DNCEntry).where(DNCEntry.phone == cleaned).limit(1)
                )
                if existing is None:
                    entry = DNCEntry(
                        phone=cleaned,
                        reason=reason,
                        source=source,
                        created_by=created_by,
                    )
                    db.add(entry)
                    await db.commit()
                    record["id"] = str(entry.id)
                else:
                    record["id"] = str(existing.id)
            persisted = True
        except DB_ERRORS as exc:
            _log_db_failure("dnc", "register_dnc_opt_out", exc)

    log.info("dnc.registered", source=source, persisted=persisted)
    return {**record, "registered": True, "persisted": persisted}


async def remove_dnc_entry(phone: str) -> bool:
    """Remove ``phone`` from the DNC registry."""
    variants = _phone_variants(phone)
    removed = False
    for v in variants:
        if v in _dnc_memory_cache:
            _dnc_memory_cache.pop(v, None)
            removed = True

    from app.db.session import AsyncSessionLocal

    if settings.db_configured and AsyncSessionLocal is not None:
        from sqlalchemy import delete

        from app.models.call import DNCEntry

        try:
            async with AsyncSessionLocal() as db:
                res = await db.execute(delete(DNCEntry).where(DNCEntry.phone.in_(variants)))
                await db.commit()
        except DB_ERRORS as exc:
            # The number stays blocked in the database, which is the safe direction.
            _log_db_failure("dnc", "remove_dnc_entry", exc)
            raise CRMUnavailableError("remove_dnc_entry", exc) from exc
        if getattr(res, "rowcount", 0):
            removed = True

    return removed


async def list_dnc_entries(limit: int = 100) -> list[dict[str, Any]]:
    """Return registered DNC entries."""
    from app.db.session import AsyncSessionLocal

    if settings.db_configured and AsyncSessionLocal is not None:
        from sqlalchemy import select

        from app.models.call import DNCEntry

        try:
            async with AsyncSessionLocal() as db:
                rows = await db.execute(
                    select(DNCEntry).order_by(DNCEntry.created_at.desc()).limit(limit)
                )
                entries = rows.scalars().all()
        except DB_ERRORS as exc:
            _log_db_failure("dnc", "list_dnc_entries", exc)
            raise CRMUnavailableError("list_dnc_entries", exc) from exc
        return [
            {
                "id": str(row.id),
                "phone": row.phone,
                "reason": row.reason,
                "source": row.source,
                "created_by": row.created_by,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in entries
        ]

    return list(_dnc_memory_cache.values())[:limit]


async def book_callback(
    *,
    lead_id: str | None,
    phone: str,
    slot_iso: str,
    notes: str = "",
    call_sid: str | None = None,
) -> dict[str, Any]:
    """Persist a callback calendar booking to DB (and memory fallback)."""
    booking_id = str(uuid.uuid4())
    entry = {
        "id": booking_id,
        "call_sid": call_sid,
        "lead_id": lead_id,
        "phone": phone,
        "slot_iso": slot_iso,
        "notes": notes,
        "status": "scheduled",
        "created_at": datetime.now(UTC).isoformat(),
    }
    from app.db.session import AsyncSessionLocal

    if settings.db_configured and AsyncSessionLocal is not None:
        from sqlalchemy import update

        from app.models.call import Call, CallbackBooking

        try:
            async with AsyncSessionLocal() as db:
                row = CallbackBooking(
                    call_sid=call_sid,
                    lead_id=lead_id,
                    phone=phone or "unknown",
                    slot_iso=slot_iso,
                    notes=notes,
                    status="scheduled",
                )
                db.add(row)
                if call_sid:
                    await db.execute(
                        update(Call).where(Call.call_sid == call_sid).values(callback_time=slot_iso)
                    )
                await db.commit()
        except DB_ERRORS as exc:
            _log_db_failure("crm", "book_callback", exc)
            raise CRMUnavailableError("book_callback", exc) from exc
        entry["id"] = str(row.id)

    _callback_memory_cache.append(entry)
    log.info("callback.booked", call_sid=call_sid, slot=slot_iso)
    return entry


async def list_callbacks(limit: int = 50) -> list[dict[str, Any]]:
    """List scheduled callback bookings."""
    from app.db.session import AsyncSessionLocal

    if settings.db_configured and AsyncSessionLocal is not None:
        from sqlalchemy import select

        from app.models.call import CallbackBooking

        try:
            async with AsyncSessionLocal() as db:
                rows = await db.execute(
                    select(CallbackBooking).order_by(CallbackBooking.created_at.desc()).limit(limit)
                )
                bookings = rows.scalars().all()
        except DB_ERRORS as exc:
            _log_db_failure("crm", "list_callbacks", exc)
            raise CRMUnavailableError("list_callbacks", exc) from exc
        return [
            {
                "id": str(row.id),
                "call_sid": row.call_sid,
                "lead_id": row.lead_id,
                "phone": row.phone,
                "slot_iso": row.slot_iso,
                "notes": row.notes,
                "status": row.status,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in bookings
        ]

    return list(reversed(_callback_memory_cache[-limit:]))


def _parse_numeric_loan_amount(raw_amount: str | None) -> float | None:
    if not raw_amount:
        return None
    lower = raw_amount.lower().replace(",", "")
    import re

    m = re.search(r"(\d+(?:\.\d+)?)", lower)
    if not m:
        return None
    val = float(m.group(1))
    if "crore" in lower or "करोड़" in lower:
        val *= 10_000_000.0
    elif "lakh" in lower or "lac" in lower or "लाख" in lower:
        val *= 100_000.0
    elif "thousand" in lower or re.search(r"\bk\b", lower):
        val *= 1_000.0
    return round(val, 2)


async def update_crm_outcome(
    *,
    phone: str,
    call_sid: str | None = None,
    intent: str | None = None,
    follow_up_action: str | None = None,
    loan_amount: str | None = None,
    callback_time: str | None = None,
) -> None:
    """Persist confirmed loan amount, callback time, and CRM status to Call and Lead."""
    if not settings.db_configured:
        return

    from sqlalchemy import select, update

    from app.db.session import AsyncSessionLocal
    from app.models.call import Call, Lead

    if AsyncSessionLocal is None:
        return

    try:
        async with AsyncSessionLocal() as db:
            if call_sid:
                call_vals: dict[str, Any] = {}
                if loan_amount is not None:
                    call_vals["loan_amount"] = loan_amount
                if callback_time is not None:
                    call_vals["callback_time"] = callback_time
                if call_vals:
                    await db.execute(
                        update(Call).where(Call.call_sid == call_sid).values(**call_vals)
                    )

            if phone:
                variants = _phone_variants(phone)
                lead = await db.scalar(select(Lead).where(Lead.phone.in_(variants)).limit(1))
                if lead is not None:
                    lead_vals: dict[str, Any] = {"updated_at": datetime.now(UTC)}
                    if intent:
                        status_map = {
                            "interested": "qualified",
                            "high_ticket": "hot",
                            "callback": "callback_scheduled",
                            "confused": "follow_up_needed",
                            "angry": "escalated",
                            "not_interested": "closed_not_interested",
                            "spam_invalid": "invalid",
                        }
                        lead_vals["status"] = status_map.get(intent, "in_progress")
                    if follow_up_action or intent:
                        lead_vals["notes"] = (
                            f"AI follow-up action: {follow_up_action or 'continue'}; "
                            f"intent: {intent or 'neutral'}"
                        )
                    numeric_amt = _parse_numeric_loan_amount(loan_amount)
                    if numeric_amt is not None:
                        lead_vals["loan_amount"] = numeric_amt
                    if callback_time is not None:
                        lead_vals["callback_time"] = callback_time
                    await db.execute(update(Lead).where(Lead.id == lead.id).values(**lead_vals))
            await db.commit()
    except DB_ERRORS as exc:
        _log_db_failure("crm", "update_crm_outcome", exc)
        raise CRMUnavailableError("update_crm_outcome", exc) from exc


async def trigger_warm_transfer(
    *,
    call_sid: str,
    target_number: str,
) -> dict[str, Any]:
    """Initiate a Twilio warm transfer (<Dial>) to a human specialist or simulate offline."""
    if not target_number.strip():
        return {"call_sid": call_sid, "transfer_status": "skipped_no_target", "escalated_to": None}

    safe_target = escape_xml_attr(target_number.strip())
    twiml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        "<Say>Connecting you to a senior loan specialist now.</Say>"
        f"<Dial>{safe_target}</Dial>"
        "</Response>"
    )

    if settings.effective_twilio_mode == "live":
        from twilio.base.exceptions import TwilioException
        from twilio.rest import Client

        client = Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)
        try:
            # The Twilio SDK is synchronous; run it off the event loop so live media
            # streams on this worker keep flowing while the REST call is in flight.
            await asyncio.to_thread(client.calls(call_sid).update, twiml=twiml)
        except (TwilioException, OSError) as exc:
            record_dependency_failure("twilio", "warm_transfer")
            log.error(
                "call.warm_transfer_failed",
                call_sid=call_sid,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            return {"call_sid": call_sid, "transfer_status": "failed", "escalated_to": None}
        result: dict[str, Any] = {
            "call_sid": call_sid,
            "transfer_status": "transferred",
            "escalated_to": target_number.strip(),
        }
    else:
        result = OfflineTwilio.transfer_call(
            call_sid=call_sid,
            target_number=target_number.strip(),
        )

    from app.db.session import AsyncSessionLocal

    if settings.db_configured and AsyncSessionLocal is not None:
        from sqlalchemy import update

        from app.models.call import Call

        try:
            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(Call)
                    .where(Call.call_sid == call_sid)
                    .values(
                        transfer_status=result["transfer_status"],
                        escalated_to=result["escalated_to"],
                    )
                )
                await db.commit()
        except DB_ERRORS as exc:
            # The transfer itself already happened; only the bookkeeping failed.
            _log_db_failure("crm", "record_warm_transfer", exc)

    log.info("call.warm_transfer", call_sid=call_sid, transfer_status=result["transfer_status"])
    return result
