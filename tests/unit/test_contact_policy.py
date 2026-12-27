"""Curated development grammar cases, deliberately not a population benchmark."""

import pytest

from app.conversation.contact_policy import explicit_call_opt_out


@pytest.mark.parametrize(
    "text",
    [
        "Kindly remove my phone number from all your marketing lists.",
        "Would you please stop contacting us?",
        "Do not call this number ever again!",
        "No further promotional calls please.",
        "Can you put me on your do-not-call list?",
        "I no longer want sales calls from you.",
        "Please stop calling and remove my number.",
        "Stop calling me right now.",
        "मुझे फिर कभी फोन मत करो।",
        "कृपया मेरा नंबर अपनी कॉलिंग सूची से हटा दीजिए।",
        "मुझे कॉल करना बंद कीजिए।",
        "मेरे नंबर पर दुबारा कॉल न करें।",
        "Kripya mujhe ab dobara phone mat karna.",
        "Mera number list se hata do.",
    ],
)
def test_explicit_caller_requests(text: str) -> None:
    assert explicit_call_opt_out(text)


@pytest.mark.parametrize(
    "text",
    [
        "Don't remove my number.",
        "I didn't say stop calling me.",
        "Do not stop calling me.",
        "Could you stop calling me tomorrow?",
        "Don't call my mother.",
        "Don't call me until Friday.",
        "Don't call me; call me tomorrow.",
        "What happens if I say stop calling?",
        "I want to unsubscribe from emails.",
        "Remove me from your do-not-call list.",
        "Is my number on your do-not-call list?",
        "Please take me off hold.",
        "I'm not interested.",
        "Stop calling these API functions.",
        "कृपया मुझे कल फोन मत करना।",
        "मेरा नंबर मत हटाओ।",
        "मेरी मां को कॉल मत करो।",
        "Mujhe abhi call mat karo.",
        "Mera number mat hatao.",
        "Remove my number and call me tomorrow.",
    ],
)
def test_scope_negation_and_scheduling_do_not_write_registry(text: str) -> None:
    assert not explicit_call_opt_out(text)


def test_configured_first_turn_and_auto_fallback_language() -> None:
    from app.api.routes.ws_twilio import CallSession

    session = CallSession("CA-policy-test")
    assert session.recognition_hint is None
    session.language_mode = "hi"
    assert session.recognition_hint == "hi"
    session.language_mode = "auto"
    session.detected_language = "hi"
    session.turn_index = 1
    assert session.recognition_hint == "hi"


async def test_deployment_scope_rejects_even_other_org_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException

    from app.core.config import settings
    from app.core.security import AuthPrincipal, Role, create_access_token, get_current_principal

    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    monkeypatch.setattr(settings, "SECRET_KEY", "local-unit-test-only-not-a-live-signing-key")
    monkeypatch.setattr(settings, "DEPLOYMENT_TENANT_ID", "one-org")
    local = AuthPrincipal("i", "u", Role.VIEWER, tenant_id="one-org")
    foreign = AuthPrincipal("j", "v", Role.ADMIN, tenant_id="other-org")
    assert (
        await get_current_principal(None, "Bearer " + create_access_token(local))
    ).user_id == "i"
    with pytest.raises(HTTPException) as caught:
        await get_current_principal(None, "Bearer " + create_access_token(foreign))
    assert caught.value.status_code == 403
