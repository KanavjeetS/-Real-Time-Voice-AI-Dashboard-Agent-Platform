"""High-precision, deterministic suppression for explicit caller requests.

Full-clause grammar prevents enrolling someone merely quoting, negating, or
temporarily restricting future calls. This is not a general multilingual NLU
model: unseen paraphrases must not be reported as confirmed registry writes.
"""

from __future__ import annotations

import re
import unicodedata

_PERSON = r"(?:me|us|(?:my|our|this) (?:phone )?number)"
_CALLS = r"(?:(?:marketing|sales|promotional|phone) )?calls"
_LIST = r"(?:(?:the|your|all|any|all your) )?(?:(?:calling|call|marketing|contact) )?lists?"
_DNC = r"(?:the |your |a )?(?:dnc|do not call|no call)(?: list)?"
_FIRST_PARTY = r"(?:me|us|my (?:phone )?number|our (?:phone )?number|this (?:phone )?number)"
_EN = (
    rf"(?:never|do not|don'?t) (?:call|contact|ring|phone)(?: {_PERSON})?(?: "
    rf"(?:ever )?again| any ?more| in (?:the )?future)?",
    rf"(?:stop|quit|cease) (?:calling|contacting|phoning|ringing)(?: "
    rf"{_PERSON})?(?: (?:ever again|again|now|right "
    rf"now|immediately|permanently|from now on))?",
    rf"(?:stop|discontinue) (?:(?:all|these|the|your|any further|all future) "
    rf")?{_CALLS}(?: to {_PERSON})?",
    rf"(?:remove|delete|exclude|unsubscribe) {_FIRST_PARTY} (?:from|off) "
    rf"(?:{_LIST}|(?:your |all |future )?{_CALLS})",
    rf"(?:take|strike) {_FIRST_PARTY} (?:off|from) {_LIST}",
    r"(?:remove|delete) (?:my|our) (?:phone )?number",
    rf"(?:add|put|place) {_FIRST_PARTY} (?:on|to) {_DNC}",
    rf"(?:i|we) (?:don'?t|do not|no longer) (?:want|wish) (?:to (?:receive|get) "
    rf")?(?:any |any more |more |further |future )?{_CALLS}(?: from you)?",
    rf"(?:no more|no further) {_CALLS}(?: (?:please|from you|to {_PERSON}))?",
    r"(?:i |we )?(?:withdraw|revoke) (?:my |our )?(?:permission|consent) "
    r"(?:for you |for your company )?to (?:phone|call|contact) (?:me|us)",
    r"(?:i |we )?(?:withdraw|revoke) (?:my |our )?(?:permission|consent) "
    r"(?:for|to) (?:all |future |any further )?(?:phone |marketing )?calls",
    r"(?:i want to )?opt (?:out|me out)(?: (?:of|from) (?:your |these |all "
    r"|future )?(?:phone |marketing |sales )?calls)",
)
_HI_PHONE = r"(?:कॉल|काल|फोन|फ़ोन|संपर्क|सम्पर्क)"
_HI_VERB = r"(?:कर|करो|करना|करें|करिए|करिये|कीजिए|कीजिये|करना है)"
_HI_NUM = r"(?:मेरा|हमारा|इस|मेरे|हमारे) (?:फोन |फ़ोन |मोबाइल )?(?:नंबर|नम्बर)"
_HI = (
    rf"(?:(?:मुझे|हमें|मेरे नंबर पर|इस नंबर पर) "
    rf")?(?:(?:अब|दोबारा|दुबारा|फिर|कभी|आगे से|अब से) ){{0,3}}{_HI_PHONE} "
    rf"(?:मत|न|नहीं) {_HI_VERB}",
    rf"(?:(?:मुझे|हमें) )?(?:दोबारा |फिर )?(?:मत|न) {_HI_VERB} {_HI_PHONE}",
    rf"(?:(?:मुझे|हमें) )?{_HI_PHONE} कर(?:ना|ने) बंद (?:करो|करें|करिए|कीजिए|कर दीजिए)",
    rf"{_HI_NUM}(?: (?:अपनी |आपकी |कॉलिंग |कॉल |संपर्क |कॉन्टैक्ट )*(?:सूची|लिस्ट) "
    rf"से)? (?:हटाओ|हटाएं|हटाएँ|हटाइए|हटाइये|हटा (?:दो|दें|दीजिए|दीजिये)|निकाल "
    rf"(?:दो|दें|दीजिए))",
    r"न[ंम]बर हटाओ",
)
_ROMAN = (
    r"(?:(?:mujhe|hamein|humein|mere number par|is number par) "
    r")?(?:(?:ab|dobara|dubara|phir|kabhi|aage se) ){0,3}(?:call|phone|fon) "
    r"(?:mat|na|nahi|nahin) (?:kar|karo|karna|kare|karen|kijiye|kariye)",
    r"(?:mat|na) (?:karo|karna) (?:call|phone)",
    r"(?:mera|hamara) (?:phone )?number(?: (?:apni |calling )?list se)? "
    r"(?:hata|hataa|nikal) (?:do|den|dijiye)",
)
_GRAMMAR = re.compile("(?:" + "|".join((*_EN, *_HI, *_ROMAN)) + ")")
_PREFIX = re.compile(
    r"^(?:(?:please|kindly|could you|can you|would you|i want you to|i would like you to|"
    r"कृपया|प्लीज|कृपा करके|kripya) )+"
)
_SUFFIX = re.compile(r" (?:please|thank you|thanks|कृपया|धन्यवाद)$")


# Scope and negation should not be silently promoted to permanent suppression.
_SCOPED = re.compile(
    r"\b(?:today|tonight|tomorrow|this week|at work|while|during|until|before|after|"
    r"email|e-mail|sms|text messages?|whatsapp|not now|my (?:mother|father|friend))\b|"
    r"(?:do not|don.?t|never) (?:stop|remove|delete|unsubscribe)|"
    r"(?:i did not|i didn.?t|if i|what (?:if|happens)|how do i|do you) |"
    r"अभी|कल|आज|शाम|बजे|ईमेल|संदेश|मैसेज|(?:नंबर|नम्बर) मत हट|"
    r"\b(?:abhi|kal|aaj|shaam|baje)\b"
)
_AMBIGUOUS_WITHDRAWAL = re.compile(
    r"withdraw|revoke|permission|consent|unsubscribe|opt.?out|do.not.call|"
    r"(?:stop|cease|discontinue|never|no longer|no more|no further|no additional|"
    r"don.?t want|do not want|don.?t wish|do not wish).{0,48}"
    r"(?:call|contact|ring|phone|dial|reach)|"
    r"(?:remove|take|strike|delete|erase|exclude).{0,40}(?:number|list|contact|call)|"
    r"(?:phone|call|ring|contact|कॉल|फोन|फ़ोन|संपर्क|सम्पर्क).{0,22}"
    r"(?:बंद|मत|नहीं|न करें|मत कर|mat|band|never|no more)|"
    r"(?:बंद|मत|नहीं|band|mat).{0,24}(?:कॉल|फोन|फ़ोन|call|phone)|"
    r"(?:सूची|लिस्ट|नंबर|नम्बर|number).{0,38}(?:हटा|निकाल|hata|nikal)|"
    r"(?:सहमति|अनुमति|इजाज़त).{0,32}(?:वापस|रद्द)|(?:no |not ).{0,30}calls"
)


def needs_contact_review(text: str) -> bool:
    value = text.casefold().replace("\u2019", "'")
    return (
        len(value) <= 1024
        and not _SCOPED.search(value)
        and bool(_AMBIGUOUS_WITHDRAWAL.search(value))
    )


def explicit_call_opt_out(text: str) -> bool:
    if not text or len(text) > 512:
        return False
    norm = unicodedata.normalize("NFKC", text).casefold().replace("\u2019", "'").replace("-", " ")
    norm = re.sub(r"[,;.!?।॥]+", " ", norm)
    norm = " ".join(norm.split())
    norm = _SUFFIX.sub("", _PREFIX.sub("", norm))
    # Also accept two explicit requests conjoined, never just a matched substring.
    clauses = re.split(r" (?:and|और|aur) ", norm, maxsplit=1)
    return all(_GRAMMAR.fullmatch(_PREFIX.sub("", clause)) is not None for clause in clauses)


# Deliberately broad only as a routing guard, never as authority to write DNC.
_CHANGE_INTENT = re.compile(
    r"do.not.call|do not (?:contact|ring|phone)|don.?t (?:call|contact|ring|phone)|"
    r"stop (?:contact|ring|call)|never (?:call|contact|ring)|quit calling|"
    r"no (?:more|further) calls|"
    r"unsubscribe|opt.?out|remove (?:my|me|our)|take (?:my|me|us) off|"
    r"(?:withdraw|revoke).{0,35}(?:consent|permission)|"
    r"(?:call|phone|kontakt) (?:mat|na|nahi)|(?:कॉल|फोन|फ़ोन).{0,12}(?:बंद|न |मत)|"
    r"(?:नंबर|नम्बर|number).{0,40}(?:हटा|निकाल|hata|nikal)|do not ring|dnc"
)
_CHANGE_PROMISE = re.compile(
    r"(?:do.not.call|do not call|calling|contact|call|suppression|dnc) list|"
    r"(?:will not|won.?t|never|no longer) (?:call|contact|ring)|"
    r"(?:removed|deleted|unsubscribed|blocked|suppressed).{0,45}(?:you|number|phone)|"
    r"(?:you|your number).{0,40}(?:removed|unsubscribed|blocked|suppressed)|"
    r"(?:opt.?out|unsubscribe).{0,22}(?:saved|confirmed|completed|registered)|"
    r"डू.नॉट.कॉल|(?:सूची|लिस्ट).{0,30}(?:जोड़|हटा)|नंबर.{0,24}(?:हटा|दर्ज)|"
    r"(?:कॉल|फोन).{0,22}(?:नहीं कर|नहीं आय)"
)


def mentions_contact_change(text: str) -> bool:
    return bool(_CHANGE_INTENT.search(text.casefold()))


def promises_contact_change(text: str) -> bool:
    return bool(_CHANGE_PROMISE.search(text.casefold()))


def contact_clarification(language: str) -> str:
    if language == "hi":
        return "आपकी कॉल सेटिंग नहीं बदली है। आगे कोई कॉल न चाहें तो कहें: मुझे दोबारा फोन मत करो।"
    return (
        "I haven't changed your calling preferences. "
        "To stop all future calls, say: stop calling me."
    )
