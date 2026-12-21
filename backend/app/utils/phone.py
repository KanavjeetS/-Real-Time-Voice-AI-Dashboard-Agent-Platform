"""E.164 phone normalization and Indian TRAI calling-hours guard."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from app.core.config import settings

# Indian mobile: 10 digits, starts 6-9
_IN_MOBILE = re.compile(r"^[6-9]\d{9}$")
_IST_OFFSET = timedelta(hours=5, minutes=30)
_E164_DIGITS = re.compile(r"^[1-9]\d{9,14}$")


def normalize_phone_e164(raw: str, default_region: str = "IN") -> str:
    """Normalize user phone input to E.164 format.

    Examples (default_region=IN):
      9000000000     -> +919000000000
      919000000000   -> +919000000000
      +919000000000  -> +919000000000
      09000000000    -> +919000000000
    """
    s = (raw or "").strip()
    if not s:
        raise ValueError("Phone number is required")
    if len(s) > settings.MAX_PHONE_LENGTH:
        raise ValueError(f"Phone number exceeds max length of {settings.MAX_PHONE_LENGTH}")

    if s.startswith("+"):
        digits = re.sub(r"\D", "", s)
        # E.164: country code never starts with 0 and the whole number is at most 15 digits.
        if not _E164_DIGITS.match(digits):
            raise ValueError("Invalid phone number")
        if digits.startswith("91") and (len(digits) != 12 or not _IN_MOBILE.match(digits[2:])):
            raise ValueError(
                "Invalid India number. Use +91 followed by a valid 10-digit mobile number"
            )
        if digits.startswith("1") and len(digits) != 11:
            raise ValueError("Invalid US number. Use +1 followed by a valid 10-digit number")
        return f"+{digits}"

    digits = re.sub(r"\D", "", s)

    if default_region.upper() == "IN":
        if len(digits) == 10 and _IN_MOBILE.match(digits):
            return f"+91{digits}"
        if len(digits) == 12 and digits.startswith("91") and _IN_MOBILE.match(digits[2:]):
            return f"+{digits}"
        if len(digits) == 11 and digits.startswith("0") and _IN_MOBILE.match(digits[1:]):
            return f"+91{digits[1:]}"

    if default_region.upper() == "US":
        if len(digits) == 10:
            return f"+1{digits}"
        if len(digits) == 11 and digits.startswith("1"):
            return f"+{digits}"

    raise ValueError(
        "Use E.164 format with country code, e.g. +919000000000 for India or +14155550100 for US"
    )


def is_within_indian_calling_hours(now_utc: datetime | None = None) -> bool:
    """Check whether current IST time falls within TRAI permitted outbound hours (09:00-21:00)."""
    utc_dt = now_utc if now_utc is not None else datetime.now(UTC)
    if utc_dt.tzinfo is None:
        utc_dt = utc_dt.replace(tzinfo=UTC)
    ist_dt = utc_dt + _IST_OFFSET
    hour = ist_dt.hour
    return settings.CALLING_HOURS_START_IST <= hour < settings.CALLING_HOURS_END_IST


def format_twilio_error(exc: Exception) -> str:
    """Format user-friendly Twilio API errors without leaking sensitive details."""
    msg = str(exc)
    lower = msg.lower()
    if "unverified" in lower or "21219" in msg:
        return (
            "Twilio trial account: this number is not verified. "
            "Verify it in Twilio Console or upgrade your Twilio account."
        )
    if "21211" in msg or ("invalid" in lower and "phone" in lower):
        return "Invalid phone number. Use E.164 format, e.g. +919000000000 for India."
    if "21608" in msg or "unverified caller id" in lower:
        return "Twilio: the From number is not verified for your account."
    return msg
