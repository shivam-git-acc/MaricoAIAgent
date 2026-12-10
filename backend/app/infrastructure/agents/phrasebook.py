"""What the deterministic agent says, per language.

An honest account of the coverage here, because overstating it would be worse than the
limitation itself:

* **Hindi and English are complete.** Every line of the conversation exists in both.
  Hindi is 30 of the 100 retailers and the language of the challenge's own example
  script, and English is the universal fallback.
* **The other eight languages have greetings, thanks and closings only.** Those are
  short, standard, verifiable phrases. The body of the conversation falls back to
  English with the retailer's language named in the opening.

The reason for the split is that inventing order-confirmation phrasing in Odia or
Assamese that I cannot verify would put unreviewable text in front of a retailer, and a
wrong read-back is worse than an English one. Full multilingual fluency is the language
model's job; this module exists so that the business layer, and all nineteen scenario
tests, run with no model at all.
"""

from __future__ import annotations

from app.domain.enums import Language

# Greetings and closings in all ten languages of Retailer_Master.
GREETINGS: dict[Language, str] = {
    Language.HINDI: "Namaste",
    Language.ENGLISH: "Hello",
    Language.MARATHI: "Namaskar",
    Language.GUJARATI: "Kem cho",
    Language.BENGALI: "Nomoshkar",
    Language.TAMIL: "Vanakkam",
    Language.TELUGU: "Namaskaram",
    Language.KANNADA: "Namaskara",
    Language.MALAYALAM: "Namaskaram",
    Language.ODIA: "Namaskar",
    Language.ASSAMESE: "Nomoskar",
}

THANKS: dict[Language, str] = {
    Language.HINDI: "Dhanyawad",
    Language.ENGLISH: "Thank you",
    Language.MARATHI: "Dhanyavad",
    Language.GUJARATI: "Aabhar",
    Language.BENGALI: "Dhonnobad",
    Language.TAMIL: "Nandri",
    Language.TELUGU: "Dhanyavadalu",
    Language.KANNADA: "Dhanyavada",
    Language.MALAYALAM: "Nandi",
    Language.ODIA: "Dhanyabad",
    Language.ASSAMESE: "Dhonyobad",
}

# Languages with a full conversational template set.
FULLY_SUPPORTED = frozenset({Language.HINDI, Language.ENGLISH})

_HINDI: dict[str, str] = {
    "ask_identity":
        "{greeting}, main Marico ki or se bol raha hoon. {outlet} se baat kar raha "
        "hoon? Aap hi se order ke baare mein baat karni thi.",
    "identity_wrong":
        "Maaf kijiye, galti se aapko disturb kiya. {thanks}.",
    "identity_confirmed":
        "{thanks}. Main aapke pichhle order ke hisaab se kuch suggest karna chahta hoon.",
    "opening_pitch":
        "{outlet} ke liye is baar ye lag raha hai: {items}. Bataiye kya bhejun?",
    "nothing_to_pitch":
        "Is waqt aapke liye koi khaas recommendation nahi hai. Aapko kuch chahiye to "
        "bataiye.",
    "line_added":
        "{line} likh liya.",
    "conversion_applied":
        "{line} likh liya -- {note}.",
    "anything_else":
        "Aur kuch chahiye, ya order final kar dun?",
    "cross_sell":
        "{display} bhi due chal raha hai -- wo bhi daal dun, ya order final kar dun?",
    "last_suggestion":
        "Samajh gaya sir. Bas ek cheez -- {display} aapne kaafi time se nahi mangwaya. "
        "Ek baar bhijwa dun?",
    "new_product":
        "Samajh gaya sir. Ek nayi cheez hai -- {display}, aajkal kaafi dukaanon mein "
        "chal raha hai. Aap abhi nahi rakhte, ek baar try karenge?",
    "how_many":
        "Theek hai. {display} ke kitne piece bhejun?",
    "which_one":
        "Theek hai. Inme se kaunsa bhejun -- {options}?",
    "ask_question": "{question}",
    "stock_limited":
        "{display} ka sirf {available} unit hi available hai abhi. {available} likh "
        "dun, ya aap quantity badalna chahenge?",
    "out_of_stock":
        "{display} abhi distributor ke paas out of stock hai. Jaise aayega, main "
        "update kar dunga.",
    "readback":
        "Main order dohra deta hoon: {lines}. Total {total} rupees. Confirm karun?",
    "readback_blocked":
        "Order confirm karne se pehle ek dikkat hai: {problem}. Pehle ye theek kar lein.",
    "order_placed":
        "Order place ho gaya. Order number {order_id}, total {total} rupees. "
        "Distributor se delivery aa jayegi. {thanks}.",
    "order_not_placed":
        "Maaf kijiye, order place nahi hua -- {reason}. Main ise aage badhwa deta hoon, "
        "aapka order abhi tak nahi laga hai.",
    "consent_qualified":
        "Theek hai, pehle wo change kar lein, phir main poora order dobara dohra dunga.",
    "consent_refused":
        "Koi baat nahi, order nahi laga rahe. Kuch badalna ho to bataiye.",
    "callback":
        "Theek hai, main {when} call karunga. {thanks}.",
    "callback_unclear":
        "Theek hai. Kis waqt call karun aapko?",
    "complaint":
        "Maaf kijiye, ye nahi hona chahiye tha. Main ise sales representative ko bhej "
        "raha hoon, wo aapse baat karenge. Reference {escalation_id}.",
    "discount":
        "Rate mere haath mein nahi hai, main sirf distributor billing price bata sakta "
        "hoon. Main aapki baat sales representative tak pahuncha deta hoon.",
    "human":
        "Bilkul, main aapko sales representative se connect karwa deta hoon. Wo aapse "
        "baat karenge.",
    "dnc":
        "Theek hai, aapka number list se hata diya hai. Ab call nahi aayega. "
        "Pareshani ke liye maaf kijiye.",
    "refusal":
        "Koi baat nahi. {thanks}, aapka din accha rahe.",
    "insight":
        "Batane ke liye {thanks}. Main ye team ko bata dunga.",
    "stock_answer": "{answer}",
    "price_answer": "{answer}",
    "unclear":
        "Maaf kijiye, main theek se samajh nahi paya. Ek baar phir bataiyega?",
    "no_disclosure":
        "Ye jaankari main aapko nahi de sakta jab tak confirm na ho ki aap {outlet} se "
        "hain.",
    "cannot_yet": "{reason}",
    "closing": "{thanks}, aapka din accha rahe.",
}

_ENGLISH: dict[str, str] = {
    "ask_identity":
        "{greeting}, I am calling from Marico. Am I speaking with someone from "
        "{outlet}? I wanted to discuss your order.",
    "identity_wrong":
        "I am sorry to have disturbed you. {thanks}.",
    "identity_confirmed":
        "{thanks}. Based on your previous orders, I have a few suggestions.",
    "opening_pitch":
        "For {outlet} this time it looks like: {items}. What shall I send?",
    "nothing_to_pitch":
        "I do not have a particular recommendation for you right now. Let me know if "
        "you need anything.",
    "line_added": "I have noted {line}.",
    "conversion_applied": "I have noted {line} -- {note}.",
    "anything_else": "Anything else, or shall I read the order back?",
    "cross_sell":
        "{display} is due as well -- shall I add that too, or read the order back?",
    "last_suggestion":
        "Understood. Just one thing -- it has been a while since you took {display}. "
        "Shall I send some across?",
    "new_product":
        "Understood. One other thing -- {display} is moving well in a lot of shops "
        "right now, and you do not stock it. Shall I send a few to try?",
    "how_many": "Right. How many units of {display} shall I send?",
    "which_one": "Right. Which of these shall I send -- {options}?",
    "ask_question": "{question}",
    "stock_limited":
        "Only {available} units of {display} are available right now. Shall I put down "
        "{available}, or would you like to change the quantity?",
    "out_of_stock":
        "{display} is out of stock at your distributor at the moment. I will let you "
        "know as soon as it is back.",
    "readback":
        "Let me read the order back: {lines}. The total is {total} rupees. Shall I "
        "confirm it?",
    "readback_blocked":
        "There is a problem before I can confirm: {problem}. Let us sort that out "
        "first.",
    "order_placed":
        "The order is placed. Order number {order_id}, total {total} rupees. Delivery "
        "will come through your distributor. {thanks}.",
    "order_not_placed":
        "I am sorry, the order was not placed -- {reason}. I am escalating it; your "
        "order has not gone through yet.",
    "consent_qualified":
        "Understood. Let us make that change first, then I will read the whole order "
        "back again.",
    "consent_refused":
        "That is fine, I will not place it. Let me know if you want anything changed.",
    "callback": "Certainly, I will call you {when}. {thanks}.",
    "callback_unclear": "Of course. What time would suit you?",
    "complaint":
        "I am sorry, that should not have happened. I am passing this to a sales "
        "representative who will get in touch. Reference {escalation_id}.",
    "discount":
        "I am not able to change the rate -- I can only quote the distributor billing "
        "price. I will pass your request to a sales representative.",
    "human":
        "Of course, I will have a sales representative get in touch with you.",
    "dnc":
        "Understood, I have removed your number from our calling list. You will not "
        "receive these calls again. Apologies for the disturbance.",
    "refusal": "That is no problem at all. {thanks}, have a good day.",
    "insight": "{thanks} for telling me. I will pass that on to the team.",
    "stock_answer": "{answer}",
    "price_answer": "{answer}",
    "unclear": "I am sorry, I did not quite follow that. Could you say it again?",
    "no_disclosure":
        "I am not able to share that until I know I am speaking with someone from "
        "{outlet}.",
    "cannot_yet": "{reason}",
    "closing": "{thanks}, have a good day.",
}

_TEMPLATES: dict[Language, dict[str, str]] = {
    Language.HINDI: _HINDI,
    Language.ENGLISH: _ENGLISH,
}


def say(language: Language, key: str, **values: object) -> str:
    """Render a line, falling back to English for languages without full templates."""
    templates = _TEMPLATES.get(language, _ENGLISH)
    template = templates.get(key) or _ENGLISH.get(key) or ""
    defaults = {
        "greeting": GREETINGS.get(language, GREETINGS[Language.ENGLISH]),
        "thanks": THANKS.get(language, THANKS[Language.ENGLISH]),
    }
    defaults.update({key: value for key, value in values.items() if value is not None})
    try:
        return template.format(**defaults).strip()
    except KeyError:
        # A missing placeholder must never crash a call. Returning the raw template is
        # ugly but visible, which is what a developer needs to see.
        return template


def is_fully_supported(language: Language) -> bool:
    return language in FULLY_SUPPORTED


# --- refusal phrasing ---------------------------------------------------------
# The service layer's questions are English: it is a business layer, not a presentation
# one. These are what the retailer actually hears when a line cannot be added, so they
# exist per language. Only Hindi is written out; everything else falls back to the
# service's own English question, which is accurate if not idiomatic.
_HINDI_REFUSALS: dict[str, str] = {
    "PRODUCT_OUT_OF_STOCK":
        "{display} abhi distributor ke paas out of stock hai. Agli delivery ke liye "
        "note kar dun, ya kuch aur dekhein?",
    "INSUFFICIENT_STOCK":
        "{display} ke sirf {available} unit available hain abhi. {available} likh dun, "
        "ya quantity badalni hai?",
    "INVENTORY_UNAVAILABLE":
        "{display} ka stock main abhi confirm nahi kar pa raha hoon. Main check karwa "
        "ke bataata hoon.",
    "AMBIGUOUS_QUANTITY":
        "Kitne unit bhejun? Thik number bata dijiye.",
    "MULTIPLE_QUANTITIES_STATED":
        "Aapne do number bataye. {display} ke kitne unit likhun?",
    "AMBIGUOUS_PRODUCT":
        "Isme kai option hain -- {options}. Inme se kaunsa chahiye?",
    "MULTIPLE_PACKS_MATCH":
        "Ye quantity kai pack mein aa sakti hai -- {options}. Kaunsa pack bhejun?",
    "UNDEFINED_UNIT_CONVERSION":
        "Is unit ko main pack mein convert nahi kar pa raha hoon. Kitne piece bhejun?",
    "MOQ_NOT_SATISFIED":
        "{display} ka minimum order isse zyada hai. Utna likh dun?",
    "UNDEFINED_BULK_UNIT":
        "Ek box mein kitne piece aate hain, ye hamare paas defined nahi hai. Aap piece "
        "mein bata dijiye, main wahi likh lunga.",
    "NON_EXACT_DIVISION":
        "Ye quantity hamare pack size mein poori nahi aati. Kitne pack bhejun?",
    "PRODUCT_NOT_FOUND":
        "Ye product hamare catalogue mein nahi hai. Kuch aur bataiye?",
    "QUANTITY_NEEDS_HISTORY":
        "{display} ka pichhla order mere paas nahi hai. Kitne unit bhejun?",
    "LINE_NOT_IN_ORDER":
        "Wo product abhi order mein nahi hai. Kitne unit jod dun?",
}

_REFUSALS: dict[Language, dict[str, str]] = {Language.HINDI: _HINDI_REFUSALS}


# A quantity the retailer never said out loud has to be said back to them, with where
# it came from. The set of anchors is closed, so these are real sentences rather than
# an English note dropped into a Hindi one.
_ANCHOR_PHRASES: dict[Language, dict[str, str]] = {
    Language.HINDI: {
        "SAME_AS_LAST": "pichhli baar ke jitna",
        "DOUBLE_LAST": "pichhli baar ({base}) se double",
        "MONTHLY_AVERAGE": "aapke mahine ke average ke hisaab se",
    },
    Language.ENGLISH: {
        "SAME_AS_LAST": "the same as last time",
        "DOUBLE_LAST": "double last time's {base}",
        "MONTHLY_AVERAGE": "your usual monthly quantity",
    },
}


def anchor_phrase(
    language: Language, anchor: str | None, *, base: int | None = None
) -> str | None:
    """How to say where a history-derived quantity came from."""
    if not anchor:
        return None
    table = _ANCHOR_PHRASES.get(language) or _ANCHOR_PHRASES[Language.ENGLISH]
    template = table.get(anchor)
    if not template:
        return None
    try:
        return template.format(base=base if base is not None else "")
    except (KeyError, IndexError):
        return template


def refusal(
    language: Language, reason_code: str | None, *, fallback: str, **values: object
) -> str:
    """The line to say when a product could not be added.

    Falls back to the service's own question rather than to a vague apology: an
    accurate English sentence is more use to a retailer than an idiomatic Hindi one
    that has lost the specifics.
    """
    template = (_REFUSALS.get(language) or {}).get(reason_code or "")
    if not template:
        return fallback
    try:
        return template.format(**values).strip()
    except KeyError:
        return fallback
