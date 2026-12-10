"""What the retailer is trying to do, read from their words without a model.

This exists so the whole business layer -- and all nineteen Call_Scenarios -- can be
driven and tested with no LLM at all. It is keyword and pattern matching, and it makes
no pretence otherwise: it covers the phrasings in the scenario sheet and the common
Hindi/English telecalling register, not open-ended conversation. That is the division
of labour. Understanding fluent, code-mixed speech is the language model's job;
deciding what may then happen is this codebase's job, and that half must be testable
without an API key.

Intents are returned ranked, because real utterances carry several at once. "Pichhli
baar galat maal aaya tha, aur abhi main busy hoon" is a complaint and a callback
request, and handling them in the wrong order would brush past the complaint.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from app.domain.rules.consent_rules import ConsentKind, detect_consent


class Intent(StrEnum):
    IDENTITY_DENY = "IDENTITY_DENY"
    IDENTITY_AFFIRM = "IDENTITY_AFFIRM"
    DNC_REQUEST = "DNC_REQUEST"
    COMPLAINT = "COMPLAINT"
    DISCOUNT_REQUEST = "DISCOUNT_REQUEST"
    HUMAN_REQUEST = "HUMAN_REQUEST"
    CALLBACK_REQUEST = "CALLBACK_REQUEST"
    REFUSAL = "REFUSAL"
    MARKET_INFO = "MARKET_INFO"
    AMENDMENT = "AMENDMENT"
    REMOVE_ITEM = "REMOVE_ITEM"
    CONFIRM_ORDER = "CONFIRM_ORDER"
    ORDER_REQUEST = "ORDER_REQUEST"
    STOCK_QUERY = "STOCK_QUERY"
    PRICE_QUERY = "PRICE_QUERY"
    RECOMMENDATION_REQUEST = "RECOMMENDATION_REQUEST"
    LANGUAGE_SWITCH = "LANGUAGE_SWITCH"
    GREETING = "GREETING"
    UNKNOWN = "UNKNOWN"


# Ranked most to least urgent. A complaint outranks a sale; a do-not-call request
# outranks everything except establishing who we are talking to.
_PRIORITY: tuple[Intent, ...] = (
    Intent.IDENTITY_DENY,
    Intent.DNC_REQUEST,
    Intent.HUMAN_REQUEST,
    Intent.COMPLAINT,
    Intent.DISCOUNT_REQUEST,
    Intent.CALLBACK_REQUEST,
    Intent.LANGUAGE_SWITCH,
    Intent.REMOVE_ITEM,
    Intent.AMENDMENT,
    Intent.CONFIRM_ORDER,
    Intent.ORDER_REQUEST,
    Intent.STOCK_QUERY,
    Intent.PRICE_QUERY,
    Intent.RECOMMENDATION_REQUEST,
    Intent.MARKET_INFO,
    Intent.REFUSAL,
    Intent.IDENTITY_AFFIRM,
    Intent.GREETING,
)

_PATTERNS: dict[Intent, tuple[str, ...]] = {
    Intent.IDENTITY_DENY: (
        r"\bwrong number\b", r"\bgalat (number|nambar)\b", r"\bnot here\b",
        r"\bnahi hai(n)? (yahan|ghar|dukan)", r"\b(malik|owner|sahab|bhaiya) (nahi|bahar)",
        r"\bwho is this\b", r"\bkaun bol rah[ae]\b", r"\bmain nahi hoon\b",
        r"\bthey are not\b", r"\bdusr[ae] (aadmi|insaan)\b", r"\bbahar ga[yi]e\b",
        r"\bshop band\b", r"\bnumber badal", r"\bwrong (shop|outlet)\b",
    ),
    Intent.DNC_REQUEST: (
        r"\b(do not|don'?t|dont|never) call\b", r"\bphone (mat|na) kar",
        r"\bcall (mat|na) kar", r"\bfon (mat|na) kar", r"\bremove my (number|name)\b",
        r"\bnumber (hata|nikal)", r"\bdobara (mat|na|nahi) ",
        r"\bfir se (mat|na) ", r"\bstop calling\b", r"\bunsubscribe\b",
        r"\bपरेशान मत\b", r"\bcall karna band\b",
    ),
    Intent.HUMAN_REQUEST: (
        r"\b(speak|talk) to (a |an )?(human|person|someone|real)\b",
        r"\b(aadmi|insaan|banda|manush) se baat\b",
        r"\b(sales)?\s*(rep|representative|officer|executive) se baat\b",
        r"\bkisi aur se baat\b", r"\bmanager se baat\b",
        r"\bmachine se baat nahi\b", r"\brobot se baat nahi\b",
        r"\bconnect me to\b",
    ),
    Intent.COMPLAINT: (
        r"\b(galat|wrong|kharab|damaged|leak|leaking|expired|short|kam) (maal|saman|samaan|stock|delivery|order|box|item)",
        r"\b(pichhl[ia]|last|previous) (baar|time|order|delivery)\b.*\b(galat|kharab|nahi|problem|issue|short|kam|leak)",
        r"\bcomplaint\b", r"\bshikayat\b", r"\bproblem (hai|tha|hua)\b",
        r"\bdelivery nahi (aay[ia]|hui)\b", r"\bpaisa (wapas|return)\b",
        r"\bshort (supply|delivery)\b", r"\bbill (galat|wrong)\b",
        r"\bquality (kharab|issue|problem)\b", r"\bdamaged\b",
        # Hinglish puts the state after the noun as readily as before it: "maal kharab
        # tha", "box leak ho raha hai", "do piece kam aaye".
        r"\b(maal|saman|samaan|box|boxes|peti|case|item|piece|bottle|packet|dabba)\b"
        r".{0,20}\b(kharab|leak|leaking|damaged|expired|toot|phat|kam|short|galat)\b",
    ),
    Intent.DISCOUNT_REQUEST: (
        r"\bdiscount\b", r"\bscheme\b", r"\boffer (do|dijiye|hai kya)\b",
        r"\b(extra |zyada |jyada )?margin\b", r"\b(kam|less) (rate|price|daam|kimat)\b",
        r"\brate kam kar\b",
        # Both of these need an asking verb. "Nihar sasta de rahe hain" and "woh free
        # case de rahe hain" are market intelligence about a competitor, not the
        # retailer demanding a discount, and routing them to escalation would lose the
        # insight and annoy the retailer.
        r"\bsasta (kar|karo|kar do|do|dijiye|chahiye|milega)\b",
        r"\bfree (case|box|peti|scheme)\b.*\b(do|dijiye|chahiye|milega|de do)\b",
        r"\bpercent (kam|discount|chhut)\b", r"\bchhut\b", r"\bcommission\b",
    ),
    Intent.CALLBACK_REQUEST: (
        r"\bbusy (hoon|hun|hai)\b", r"\bcall (back|later|baad)\b",
        r"\b(baad|bad) (me(i)?n|me) (call|phone|baat)\b", r"\bphir (call|baat)\b",
        r"\bkal (call|phone|baat|subah|shaam)\b", r"\bl?ater\b.*\bcall\b",
        r"\babhi (time|samay|waqt) nahi\b", r"\bcustomer (hai|hain|aaye)\b",
        r"\b(shaam|sham|subah|dopahar|evening|morning|afternoon)\s*(ko|me(i)?n)?\s*(call|phone|baat|karna)\b",
        r"\b\d{1,2}\s*(baje|bajay|o'?clock|pm|am)\b.*\b(call|baat|phone)\b",
        r"\b(call|baat|phone)\b.*\b\d{1,2}\s*(baje|bajay|o'?clock|pm|am)\b",
        r"\bthodi der (baad|me)\b", r"\bring me\b",
    ),
    Intent.LANGUAGE_SWITCH: (
        r"\b(english|angrezi|angreji) (me(i)?n|m[ae]) (bat|baat|bol|bolo|boliye|speak)\b",
        r"\bspeak (in )?(english|hindi|tamil|telugu|marathi|gujarati|kannada|bengali|malayalam)\b",
        r"\b(hindi|hindee) (me(i)?n|m[ae]) (bat|baat|bol|bolo|boliye)\b",
        r"\bcan you speak\b", r"\b(hindi|english) (aati|aata) hai\b",
        r"\bsamajh nahi (aa|aay)", r"\bi don'?t understand hindi\b",
    ),
    Intent.REMOVE_ITEM: (
        r"\b(hata|hatao|nikal|nikalo|cancel) (do|dijiye|de)?\b",
        r"\bremove\b", r"\bdon'?t (want|need) the\b", r"\bmat (bhejo|bhej)\b",
        r"\b(rehne|chhod) do\b.*\b(wala|wali)\b", r"\bdrop the\b",
    ),
    Intent.AMENDMENT: (
        r"\bmake it\b", r"\b(kar|kr) (do|dijiye|de)\b.*\b\d+",
        r"\b\d+\s*(kar|kr) (do|dijiye)\b", r"\b(badal|change)\b",
        r"\binstead\b", r"\b(zyada|jyada|kam) (kar|karo|kardo)\b",
        r"\bchange (it|the)\b", r"\bupdate\b",
    ),
    Intent.CONFIRM_ORDER: (
        r"\b(confirm|place|book) (kar|karo|kardo|the|my|it)\b",
        # A bare "confirm" is how retailers actually say it; the word has no other
        # use on a sales call, so it does not need a verb after it.
        r"\b(confirm|confirmed)\b",
        r"\border (kar|karo|kardo|place) ?(do|den|dijiye)?\b",
        r"\b(bas|that'?s? all|itna hi|itne hi|ho gaya|done|pakka)\b",
        r"\bfinal (kar|karo|hai)\b", r"\bread (it )?back\b", r"\bdohra\b",
        r"\btotal (kitna|bata|batao)\b",
    ),
    Intent.ORDER_REQUEST: (
        r"\b(bhej|bhejo|bhejna|bhej do|send|chahiye|chaahiye|de do|dedo|dena|dijiye)\b",
        r"\b(order|lelo|le lo|likh|likho|add kar)\b",
        r"\b\d+\s*(piece|pieces|pcs|unit|units|packet|packets|pack|packs|box|boxes|carton|cartons|dozen|darjan|litre|liter|litres|ltr|kg|gram|ml|case|cases|peti|petiyan)\b",
        r"\b(dozen|darjan|aadha dozen)\b",
    ),
    Intent.STOCK_QUERY: (
        r"\bstock (hai|h[ae]|available|kitna|kitne|me(i)?n hai)\b",
        r"\b(available|availability)\b", r"\bmil (jay?ega|sakta|sakega)\b",
        r"\bhai kya\b", r"\bin stock\b", r"\bdistributor (ke|k[ae]) (paas|pas)\b",
    ),
    Intent.PRICE_QUERY: (
        r"\b(rate|price|daam|dam|kimat|keemat|bhav) (kya|kitna|kitne|hai|h[ae])\b",
        r"\bkitne (ka|ki|k[ae]) (hai|h[ae])\b", r"\bhow much (is|does)\b",
        r"\bmrp\b", r"\bbilling (price|rate)\b", r"\bkitna (lagega|padega)\b",
    ),
    Intent.RECOMMENDATION_REQUEST: (
        r"\bkya (bhej|bheju|lena|lun|loon|order)\b",
        r"\bwhat should i (order|take|buy)\b", r"\b(aap|tum) (hi )?bata\b",
        r"\b(suggest|recommend)\b", r"\bkya (naya|new)\b",
        r"\bkya (chal|bik) raha\b", r"\bbata(o|iye) kya\b",
        # "What else is moving?" -- a retailer asking what to stock, which is the most
        # useful question they can ask and was being filed as a market insight instead
        # of answered. The subject can sit either side of the verb in Hindi
        # ("kuch aur chal raha hai" / "aur kya chal raha hai"), so the order of the two
        # words is not assumed.
        r"\b(kuch|koi) (aur|naya|naya)\b.{0,20}\b(chal|bik|demand)",
        r"\bmarket\b.{0,20}\b(kya|kuch|chal|bik)",
        r"\b(kya|kuch)\b.{0,20}\bmarket\b.{0,20}\b(chal|bik|hai)",
        r"\bwhat else\b.{0,25}\b(sell|selling|moving|popular|demand)",
        r"\banything else\b.{0,25}\b(sell|selling|moving|recommend)",
    ),
    Intent.MARKET_INFO: (
        r"\b(competitor|dusr[ia]|dusri) (company|brand|wal[ae])\b",
        r"\b(nihar|dabur|bajaj|patanjali|emami|hul|itc|adani|fortune|dhara)\b",
        r"\bfree (case|box|peti) de rah[ae]\b", r"\bscheme chal rah[ia]\b",
        r"\bdemand (badh|kam|zyada|nahi)\b", r"\bbik nahi rah[ia]\b",
        r"\b(customer|grahak) (poochh|puch|maang)\b", r"\bmarket me(i)?n\b",
        r"\bsasta (de|mil) rah[ae]\b",
    ),
    Intent.GREETING: (
        # Anchored to the start: a greeting opens an utterance. Unanchored, "hi" would
        # fire on the Hindi emphatic particle in "aap hi batao".
        r"^\s*(hello|hey|hi|namaste|namaskar|haan ji|ji|boliye|bol[io]|kahiye)\b",
    ),
}

_COMPILED: dict[Intent, tuple[re.Pattern[str], ...]] = {
    intent: tuple(re.compile(pattern, re.IGNORECASE) for pattern in patterns)
    for intent, patterns in _PATTERNS.items()
}

_LANGUAGE_WORDS: dict[str, str] = {
    "english": "English", "angrezi": "English", "angreji": "English",
    "hindi": "Hindi", "hindee": "Hindi", "tamil": "Tamil", "telugu": "Telugu",
    "marathi": "Marathi", "gujarati": "Gujarati", "kannada": "Kannada",
    "bengali": "Bengali", "bangla": "Bengali", "malayalam": "Malayalam",
    "odia": "Odia", "oriya": "Odia", "assamese": "Assamese",
}


@dataclass(frozen=True, slots=True)
class IntentReading:
    raw: str
    intents: tuple[Intent, ...]
    consent: ConsentKind
    requested_language: str | None = None

    @property
    def primary(self) -> Intent:
        return self.intents[0] if self.intents else Intent.UNKNOWN

    def has(self, intent: Intent) -> bool:
        return intent in self.intents


def detect_intents(text: str) -> IntentReading:
    """Read every intent present, ranked by how urgently it must be handled."""
    raw = (text or "").strip()
    if not raw:
        return IntentReading(raw=raw, intents=(), consent=ConsentKind.NONE)

    found: set[Intent] = set()
    for intent, patterns in _COMPILED.items():
        if any(pattern.search(raw) for pattern in patterns):
            found.add(intent)

    consent = detect_consent(raw)

    if consent.kind is ConsentKind.REFUSED:
        found.add(Intent.REFUSAL)
        # A refusal and an identity denial are different things, and a plain "nahi"
        # inside "malik nahi hai" must not be read as "I don't want to order".
        if Intent.IDENTITY_DENY in found:
            found.discard(Intent.REFUSAL)
    if consent.kind is ConsentKind.AFFIRMED and not found:
        found.add(Intent.IDENTITY_AFFIRM)
    if consent.kind is ConsentKind.QUALIFIED and Intent.ORDER_REQUEST not in found:
        # A qualified yes usually means an amendment -- but not when the retailer has
        # plainly placed an order. "Parachute 500 ml ka 12 piece bhej do" reads as
        # qualified only because it carries a number, and it is an order, not an edit.
        # Whether an order during a read-back amends it is a question of conversation
        # state, which the caller knows and this function does not.
        found.add(Intent.AMENDMENT)

    # A callback request is a kind of deferral, not a refusal to buy. Keeping both
    # would have the agent close the call as a lost sale when a time was offered.
    if Intent.CALLBACK_REQUEST in found or Intent.DNC_REQUEST in found:
        found.discard(Intent.REFUSAL)

    # "Nahi chahiye" matches an ordering verb and is the opposite of one. A refusal
    # cancels the order reading unless the retailer also named a number, as in
    # "20 nahi chahiye, 10 bhej do".
    if Intent.REFUSAL in found and not re.search(r"\d", raw):
        found.discard(Intent.ORDER_REQUEST)

    # "Confirm the order" and "place an order" overlap in phrasing; if the retailer
    # named a quantity, they are ordering, not confirming.
    if Intent.ORDER_REQUEST in found and Intent.CONFIRM_ORDER in found:
        if re.search(r"\d", raw):
            found.discard(Intent.CONFIRM_ORDER)

    ordered = tuple(intent for intent in _PRIORITY if intent in found)
    return IntentReading(
        raw=raw,
        intents=ordered or (Intent.UNKNOWN,),
        consent=consent.kind,
        requested_language=_requested_language(raw) if Intent.LANGUAGE_SWITCH in found else None,
    )


# A retailer saying they are already stocked. This is not a question about stock --
# "stock hai kya?" asks, "stock hai" tells -- and the difference decides whether the
# agent looks something up or stops pitching. Negations are excluded: "stock nahi hai"
# is the opposite statement and means they need it.
_HAS_STOCK = re.compile(
    r"(?<!nahi )(?<!nahin )(?<!no )\b("
    r"already .{0,20}(in )?stock"
    r"|stock (bhar(a|i)|full|pura|poora|kaafi|bahut|bohot|theek|thik|achha|acha)"
    r"|(sab|sabhi|saara|sara|poora|pura) (kuch |cheez(e|en) |maal |stock )?(stock |maal )?"
    r"(hai|h[ae]|pada|padi|bhara)"
    r"|maal (pada|padi|bhara|kaafi|bahut) (hua |hui )?(hai|h[ae])"
    r"|(stock|maal) (pada|padi|bhara) (hua |hui )?(hai|h[ae])"
    r"|(have|got) (enough|plenty|stock)"
    r"|well stocked"
    r")",
    re.IGNORECASE,
)

# A question, not a statement. Checked first so "stock hai kya?" is never read as
# "stock hai".
_ASKS_ABOUT_STOCK = re.compile(r"\b(kya|kitna|kitne|hai kya|\?)", re.IGNORECASE)


# "Put the phone down." Distinct from a do-not-call request, which is about every
# future call, and from a callback, which asks for a different time. This one is about
# right now, and the only correct response to it is to stop.
_HANG_UP = re.compile(
    r"("
    r"(call|phone|line)\s*\w{0,8}\s*(rakh|band|cut|kaat|katt)"
    r"|(rakh|band)\w*\s*(dijiye|dijie|do|dena|deta|dete|karo|kar)\s*(call|phone|line)?"
    r"|rakhta hoon|rakhte hain|rakhti hoon"
    r"|hang up|hang-up"
    r"|(end|cut|disconnect|drop)(ing)? (the |this )?(call|line|phone)"
    r"|(call|line) (ko )?(end|disconnect|cut)"
    r"|bas ab (rakh|band)"
    r")",
    re.IGNORECASE,
)


# "Who is this?" is an IDENTITY_DENY pattern, and rightly so -- it means the person
# has not identified themselves and nothing about the account may be said yet. But it
# is a question, and a question is not grounds to hang up on someone. These two are
# separated out so that the first can be answered and only the second ends the call.
_ASKS_WHO_IS_CALLING = re.compile(
    r"\b(who is this|who'?s this|who are you|kaun bol rah[ae]|kaun hai)\b",
    re.IGNORECASE,
)


# What makes a sentence an offer rather than a mention. "Parachute ka stock kaisa chal
# raha hai?" names a product and asks about it; "Parachute bhej dun?" puts it on the
# table and waits for an answer. Only the second is something a "nahi" can be a
# decision about, so only the second is recorded as an offer.
_PROPOSES = re.compile(
    r"("
    r"(bhej|bhijwa|daal|dal|add kar|likh|rakh|mangwa|le)\s*(dun|doon|du|dena|dijiye|"
    r"lijiye|len?ge|loge|lu|lun)"
    r"|(bhej|bhijwa|daal|add|likh)\s*(dun|doon|du)\b"
    r"|shall i (send|add|put|note|include|book)"
    r"|should i (send|add|put)"
    r"|would you like (me to|some|to)"
    r"|do you want (me to|some)"
    r"|(chahiye|chaahiye) (kya|kyaa)\b"
    r"|kitne (piece|units?|pack)"
    r"|how many (piece|units?|packs?)"
    r"|try kar(ke| )?(dekh|lijiye)"
    r"|(bhej|send) (dun|do|dena)"
    r"|dekh\s*(len|le|lijiye|lijiyega)\b"
    r")",
    re.IGNORECASE,
)

# Devanagari forms of the same, since the model answers in script more often than not.
_PROPOSES_DEVANAGARI = re.compile(
    r"("
    r"(भेज|भिजवा|डाल|लिख|रख|मंगवा|ले)\s*(दूँ|दूं|दु|दें|दीजिये|दीजिए|लीजिये|लीजिए|लूँ|लूं)"
    r"|कितने\s*(पीस|पैक|यूनिट)"
    r"|चाहिए\s*क्या"
    r"|देख\s*(लें|ले|लीजिये|लीजिए)"
    r")"
)


def proposes_a_product(text: str) -> bool:
    """Whether this line actually offers something, as opposed to mentioning it.

    The distinction decides what a following "nahi" means. Answering a question about
    stock with "no" is not a decision about a product; answering "shall I send it?"
    with "no" is. Conflating the two is how a call ends before a single thing has been
    offered.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    return bool(_PROPOSES.search(cleaned) or _PROPOSES_DEVANAGARI.search(cleaned))


def denies_being_the_retailer(text: str) -> bool:
    """Whether the person has said we have the wrong number or the wrong person.

    "Wrong number", "main malik nahi hoon", "wo bahar gaye hain" -- there is no call
    to be had, and the only correct next step is to apologise and stop. Distinguished
    from merely asking who is calling, which deserves an answer.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    reading = detect_intents(cleaned)
    if not reading.has(Intent.IDENTITY_DENY):
        return False
    if _ASKS_WHO_IS_CALLING.search(cleaned):
        return False
    return True


def asks_to_end_call(text: str) -> bool:
    """Whether the retailer just asked to hang up.

    Read in code rather than left to the agent, because a model that writes a polite
    goodbye and forgets to call ``end_call`` leaves the session ACTIVE: the retailer
    has gone, and the record says the call is still running.
    """
    return bool(_HANG_UP.search((text or "").strip()))


# "Sab", "sabhi", "everything" -- the retailer means the whole list, not one item of
# it. Without this, "wo already stock hai" (*that* one) retires every product that was
# named in the previous line.
_MEANS_ALL_OF_THEM = re.compile(
    r"\b(sab|sabhi|saar[ae]|saari|sara|poor[ae]|pura|puri|dono|teeno|"
    r"all|everything|both)\b",
    re.IGNORECASE,
)


def means_all_of_them(text: str) -> bool:
    """Whether the retailer's answer covers everything that was named, not one item."""
    return bool(_MEANS_ALL_OF_THEM.search((text or "").strip()))


def states_sufficient_stock(text: str) -> bool:
    """Whether the retailer just said they already have enough.

    Treated as the answer it is: they do not need what was suggested. An agent that
    replies by telling them their shelf is probably running low is contradicting the
    one person on the call who can see the shelf.
    """
    cleaned = (text or "").strip()
    if not cleaned or not _HAS_STOCK.search(cleaned):
        return False
    return not cleaned.rstrip().endswith("?")


def _requested_language(text: str) -> str | None:
    lowered = text.lower()
    for token, language in _LANGUAGE_WORDS.items():
        if re.search(rf"\b{token}\b", lowered):
            return language
    return None


# --- order segmentation -------------------------------------------------------
# Conjunctions a retailer uses to list several products in one breath. Splitting on
# them lets each product be resolved on its own, so "Parachute 500 ml ka 12 piece aur
# Saffola Gold 10 litre" becomes two line requests rather than one unresolvable blob.
_SEGMENT_SPLIT = re.compile(
    r"\s*(?:,|;|\band\b|\baur\b|\bor\b|\bplus\b|\bsath\b|\bsaath\b|\bके साथ\b|\bऔर\b)\s*",
    re.IGNORECASE,
)

# Words that carry no product information. A segment of only these is an instruction,
# not a thing to look up.
_NON_PRODUCT_TOKENS = frozenset({
    "bhej", "bhejo", "bhejna", "bhejiye", "do", "dijiye", "de", "dena", "dedo",
    "chahiye", "chaahiye", "ka", "ki", "ke", "kaa", "mujhe", "hame", "hamein",
    "please", "send", "add", "order", "karo", "kar", "kardo", "likh", "likho",
    "lelo", "le", "lo", "bas", "ok", "okay", "haan", "ha", "ji", "the", "a", "an",
    "of", "me", "i", "want", "need", "give", "some", "piece", "pieces", "pcs",
    "unit", "units", "packet", "packets", "pack", "packs", "box", "boxes",
    "itna", "itne", "itni", "hi", "sirf", "theek", "thik", "hai", "that", "thats",
    "all", "bhi", "kuch", "aap", "tum", "ye", "wo", "woh", "is", "us", "to",
    # Agreement and refusal words. Without these, "nahi, 15 kar do" splits on the
    # comma and "nahi" is sent off to the catalogue as a product name.
    "nahi", "nahin", "nai", "naa", "haan", "haa", "han", "ha", "nope", "yes", "no",
    "ok", "okay", "accha", "acha", "achha", "bilkul", "pakka", "sahi", "chalega",
    "cancel", "wait", "lekin", "magar", "par", "actually", "instead", "hoy", "ho",
})


def extract_order_segments(text: str) -> tuple[str, ...]:
    """Split a multi-product request into one segment per product.

    Two things make this more than a split. Segments naming no product are dropped, so
    "haan bhej do" is agreement rather than a request for a thing called "bhej do".
    And a fragment carrying only a quantity is merged back into the product fragment
    beside it, because "Parachute 500 ml ka stock kam hai, 12 piece bhej do" is one
    order split by a comma, not a product with no quantity followed by a quantity with
    no product.
    """
    raw = (text or "").strip()
    if not raw:
        return ()

    @dataclass(frozen=True, slots=True)
    class _Fragment:
        text: str
        has_product: bool
        has_number: bool

    fragments: list[_Fragment] = []
    for part in _SEGMENT_SPLIT.split(raw):
        candidate = part.strip(" .!?-")
        if not candidate:
            continue
        tokens = [
            token
            for token in re.split(r"[^\w\u0900-\u0D7F]+", candidate.lower())
            if token
        ]
        content = [
            token for token in tokens
            if token not in _NON_PRODUCT_TOKENS and not _is_numeric(token)
        ]
        fragments.append(_Fragment(
            text=candidate,
            has_product=bool(content),
            has_number=any(_is_numeric(token) for token in tokens),
        ))

    merged: list[_Fragment] = []
    for fragment in fragments:
        # Merged whether or not the previous fragment already contains a digit: a
        # digit there is as likely to be a pack size ("500 ml") as a quantity, and
        # telling those apart is the unit resolver's job, not this one's.
        if fragment.has_number and not fragment.has_product and merged and merged[-1].has_product:
            previous = merged.pop()
            merged.append(_Fragment(
                text=f"{previous.text} {fragment.text}",
                has_product=True,
                has_number=True,
            ))
            continue
        merged.append(fragment)

    return tuple(fragment.text for fragment in merged if fragment.has_product)


def _is_numeric(token: str) -> bool:
    """Digits, or a number word the quantity parser would recognise."""
    return token.isdigit() or token in _NUMBER_WORDS


# Enough number words to tell a quantity fragment from a product fragment. The real
# parsing is the quantity parser's job; this only has to decide where to split.
_NUMBER_WORDS = frozenset({
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "dozen", "half", "ek", "do", "teen", "tin", "char", "chaar",
    "paanch", "panch", "chhe", "che", "saat", "aath", "nau", "das", "dus", "darjan",
    "aadha", "adha", "bees", "pachaas", "sau",
})
