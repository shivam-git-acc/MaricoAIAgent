"""Reading agreement, refusal and hesitation out of what the retailer actually said.

This module exists so that consent to an order is never something the language model
asserts. The orchestrator runs the retailer's own words through here, and only an
``AFFIRMED`` result lets ``submit_confirmed_order`` be offered at all. A model that
decides the retailer agreed cannot make that true.

The hardest case, and the one that matters commercially, is the qualified yes.
"Haan theek hai, lekin 10 kar do" opens with two affirmations and is not consent to
anything -- it is an amendment. Treating it as agreement would place an order the
retailer did not ask for, which is the single most damaging thing this system could do.
So an affirmation combined with any change cue returns ``QUALIFIED``, never
``AFFIRMED``.

Coverage spans the ten languages in Retailer_Master, in both script and the romanised
spellings a speech-to-text engine actually produces.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class ConsentKind(StrEnum):
    AFFIRMED = "AFFIRMED"
    REFUSED = "REFUSED"
    QUALIFIED = "QUALIFIED"       # agreement with a condition or change attached
    NONE = "NONE"                 # nothing either way was said


@dataclass(frozen=True, slots=True)
class ConsentSignal:
    kind: ConsentKind
    raw: str
    matched: tuple[str, ...] = ()
    change_cues: tuple[str, ...] = ()
    note: str | None = None

    @property
    def is_consent(self) -> bool:
        """The only property the confirmation gate reads."""
        return self.kind is ConsentKind.AFFIRMED


# --- affirmations -------------------------------------------------------------
# Whole-word matches only. Substring matching would read "haan" inside a longer word
# and "ok" inside "stock", which on a read-back turn would be catastrophic.
_AFFIRM = (
    # English
    "yes", "yeah", "yep", "yup", "ok", "okay", "okey", "sure", "correct", "right",
    "confirm", "confirmed", "confirmj", "agreed", "fine", "good", "done", "perfect",
    "absolutely", "definitely", "please do", "go ahead", "place it", "place the order",
    "book it", "send it", "that works", "sounds good", "all good", "no problem",
    # Hindi / Hinglish, romanised and Devanagari
    # "ji" and "jee" are deliberately absent on their own: in Hindi a bare "ji" is an
    # honorific at least as often as it is a yes, so "Sharma ji bol raha hoon" would
    # otherwise read as agreement. Only the unambiguous pairings are listed.
    "haan", "haa", "han", "ha", "hain", "hanji", "haanji", "ji haan", "haan ji",
    "theek", "thik", "theek hai", "thik hai", "sahi", "sahi hai", "bilkul", "pakka",
    "chalega", "accha", "acha", "achha", "kar do", "kar dijiye", "bhej do",
    "bhej dijiye", "bhejo", "order kar do", "likh lo",
    "हाँ", "हां", "ठीक", "ठीक है", "बिल्कुल", "सही", "भेज दो", "कर दो",
    # Marathi
    "hoy", "ho", "barobar", "होय", "बरोबर",
    # Gujarati
    "haan ji bhai", "sachu", "barabar", "હા", "બરાબર",
    # Bengali
    "hyan", "hyaa", "hobe", "thik ache", "হ্যাঁ", "ঠিক আছে",
    # Tamil
    "aama", "aamaam", "seri", "sari", "ஆம்", "சரி",
    # Telugu
    "avunu", "sare", "alage", "అవును", "సరే",
    # Kannada
    "howdu", "haudu", "sari agide", "ಹೌದು", "ಸರಿ",
    # Malayalam
    "athe", "sheri", "ശരി", "അതെ",
    # Odia / Assamese
    "haan hoiba", "hoiba", "thik achi", "হয়", "ହଁ",
)

# --- refusals -----------------------------------------------------------------
_REFUSE = (
    "no", "nope", "nah", "not now", "not today", "not interested", "no thanks",
    "no thank you", "don't", "do not", "dont", "cancel", "cancel it", "forget it",
    "leave it", "stop", "skip it", "never mind", "nevermind",
    "nahi", "nahin", "nai", "naa", "mat", "mat bhejo", "nahi chahiye",
    "zarurat nahi", "rehne do", "rehne dijiye", "abhi nahi", "baad mein",
    "नहीं", "नही", "मत", "रहने दो", "अभी नहीं",
    "nako", "nko", "नको",                       # Marathi
    # Bare "na" is absent on purpose: in Hindi it is a tag-question particle, so
    # "theek hai na" -- which is agreement -- would otherwise read as a refusal.
    "nei", "lagbe na", "না",                    # Bengali
    "illai", "vendaam", "இல்லை", "வேண்டாம்",       # Tamil
    "ledu", "vaddu", "లేదు", "వద్దు",              # Telugu
    "illa", "beda", "ಇಲ್ಲ", "ಬೇಡ",               # Kannada
    "venda", "illa ketto", "വേണ്ട",              # Malayalam
    "nuhe", "darkar nahin", "ନାହିଁ",             # Odia
)

# --- change cues --------------------------------------------------------------
# Words that turn an affirmation into an amendment. The list is deliberately broad:
# over-detecting a change costs one extra clarifying question, while under-detecting
# one places an order the retailer did not agree to.
_CHANGE_CUES = (
    "but", "however", "instead", "except", "actually", "wait", "hold on", "change",
    "make it", "only", "just", "less", "more", "fewer", "reduce", "increase",
    "remove", "drop", "add", "also", "replace", "double", "half",
    "lekin", "magar", "par", "parantu", "balki", "sirf", "bas", "kam", "kam karo",
    "zyada", "jyada", "badal", "badal do", "hata", "hata do", "nikal", "nikal do",
    "aur", "thoda", "thodi", "ek minute", "ruko", "ruk", "chhodo",
    "लेकिन", "मगर", "सिर्फ", "कम", "ज्यादा", "बदल", "हटा", "और", "रुको", "थोड़ा",
    "pan", "fakt", "kami",                      # Marathi
    "kintu", "sudhu", "kom",                    # Bengali
    "aanaal", "matum", "kuraivu",               # Tamil
    "kaani", "matrame", "takkuva",              # Telugu
    "aadare", "maatra", "kadime",               # Kannada
    "pakshe", "maathram",                       # Malayalam
    "parantu", "kebala",                        # Odia
)

# Refusals that reject the whole thing, as opposed to correcting part of it. These are
# never downgraded to an amendment, however many numbers follow them.
_WHOLESALE_REFUSALS = frozenset({
    "nahi chahiye", "zarurat nahi", "not interested", "no thanks", "no thank you",
    "cancel", "cancel it", "forget it", "leave it", "rehne do", "rehne dijiye",
    "never mind", "nevermind", "stop", "skip it", "not today", "not now",
    "abhi nahi", "baad mein", "mat bhejo", "vendaam", "vaddu", "beda", "venda",
    "nako", "lagbe na",
})

_QUESTION_CUES = (
    "kitna", "kitne", "kya", "how much", "how many", "what", "why", "when",
    "price", "rate", "kimat", "daam", "discount", "scheme", "offer",
)

_TOKEN_SPLIT = re.compile(r"[^\wऀ-ൿ]+", re.UNICODE)


def _normalise(text: str) -> tuple[str, list[str]]:
    lowered = (text or "").strip().lower()
    tokens = [token for token in _TOKEN_SPLIT.split(lowered) if token]
    return lowered, tokens


def _find(phrases: tuple[str, ...], lowered: str, tokens: list[str]) -> list[str]:
    """Match multi-word phrases against the text and single words against tokens.

    Single words are matched on token boundaries, never as substrings: "ok" must not
    fire on "stock", and "ha" must not fire on "haan nahi chahiye".
    """
    token_set = set(tokens)
    found: list[str] = []
    for phrase in phrases:
        if " " in phrase:
            if phrase in lowered:
                found.append(phrase)
        elif phrase in token_set:
            found.append(phrase)
    return found


# Acknowledgement, not agreement. In Hindi "accha" is a discourse marker -- "I see",
# "right" -- at least as often as it is a yes, and it is also the ordinary adjective
# for "good". A live call placed a Rs 936 order on "recommend kijiye acha kuch"
# ("recommend something good"), because the word was read as consent to a read-back.
#
# On their own these downgrade to QUALIFIED, which is on the safe side of the gate: no
# order is submitted and the agent asks once more. The module's own asymmetry argues
# for it -- hearing a refusal as agreement is far more costly than the reverse, and
# hearing a backchannel as agreement is the same mistake. Paired with a real
# affirmation ("accha theek hai") the strong word decides, and nothing changes.
_WEAK_AFFIRM = frozenset({
    "accha", "acha", "achha", "good", "right",
})


def detect_consent(text: str) -> ConsentSignal:
    """Classify a retailer utterance for the confirmation gate."""
    lowered, tokens = _normalise(text)
    if not tokens:
        return ConsentSignal(kind=ConsentKind.NONE, raw=text or "")

    refusals = _find(_REFUSE, lowered, tokens)
    affirmations = _find(_AFFIRM, lowered, tokens)
    changes = _find(_CHANGE_CUES, lowered, tokens)
    questions = _find(_QUESTION_CUES, lowered, tokens)

    # A refusal wins over an affirmation in the same breath. "Haan nahi chahiye" and
    # "yes, no, cancel that" both mean no, and the asymmetry is on purpose: hearing a
    # refusal as agreement is far more costly than the reverse.
    if refusals:
        wholesale = [phrase for phrase in refusals if phrase in _WHOLESALE_REFUSALS]
        correcting = bool(changes) or _has_bare_number(tokens)

        if correcting and not wholesale:
            # "Nahi, 15 kar do" rejects the quantity, not the order. Closing the call
            # here would walk away from a retailer who was in the middle of buying.
            # Still not consent -- qualified is on the safe side of the gate -- so the
            # downgrade cannot cause an order to be placed.
            return ConsentSignal(
                kind=ConsentKind.QUALIFIED, raw=text,
                matched=tuple(refusals), change_cues=tuple(changes),
                note=(
                    "the refusal came with a correction attached; read as an amendment "
                    "rather than as declining the order"
                ),
            )

        return ConsentSignal(
            kind=ConsentKind.REFUSED, raw=text, matched=tuple(refusals),
            change_cues=tuple(changes),
            note=(
                "a refusal was heard alongside an affirmation; treated as a refusal"
                if affirmations else None
            ),
        )

    if affirmations and (changes or questions or _has_bare_number(tokens)):
        return ConsentSignal(
            kind=ConsentKind.QUALIFIED, raw=text, matched=tuple(affirmations),
            change_cues=tuple(changes or questions),
            note=(
                "agreement came with a change or a question attached; this is not "
                "consent to the order as read back"
            ),
        )

    if affirmations:
        if all(phrase in _WEAK_AFFIRM for phrase in affirmations):
            return ConsentSignal(
                kind=ConsentKind.QUALIFIED, raw=text, matched=tuple(affirmations),
                note=(
                    "only an acknowledgement was heard, which in Hindi is as often "
                    "\"I see\" as it is \"yes\"; ask for a clear confirmation"
                ),
            )
        return ConsentSignal(
            kind=ConsentKind.AFFIRMED, raw=text, matched=tuple(affirmations)
        )

    return ConsentSignal(kind=ConsentKind.NONE, raw=text, change_cues=tuple(changes))


def _has_bare_number(tokens: list[str]) -> bool:
    """A quantity in a confirmation turn almost always means an amendment.

    "Haan 15 kar do" is not consent to a read-back of 12. Ordinals and years would be
    false positives, but neither occurs in this conversation.
    """
    return any(token.isdigit() for token in tokens)


def mentions_amendment(text: str) -> bool:
    """Whether the retailer appears to be changing the order rather than answering."""
    lowered, tokens = _normalise(text)
    return bool(_find(_CHANGE_CUES, lowered, tokens)) or _has_bare_number(tokens)
