"""Parse a retailer's spoken quantity.

The challenge asks the agent to "understand quantities, including colloquial
expressions", and two of the live surprise scenarios are quantity scenarios: CS11
("send a few more than last time") and CS07 ("10 boxes instead of 10 pieces").

The hard requirement is not breadth of vocabulary -- it is knowing when to stop. A
parser that maps "thoda zyada" to some plausible number has invented an order. So this
module classifies rather than guesses:

    EXACT              a definite count was stated: "15", "pandrah", "ek dozen"
    HISTORY_REFERENCE  anchored on past purchases: "same as last time". Resolvable, but
                       only by the service that can read Purchase_History -- and
                       "a few more than last time" is *not* resolvable even then, so it
                       is AMBIGUOUS with the anchor recorded.
    AMBIGUOUS          vague: "thoda", "kuch", "a few". Must produce a question.
    NONE               no quantity present at all.

Numerals cover Devanagari digits, English words, and romanised Hindi as a telecaller
actually hears it -- including the spelling variants ("paanch"/"panch",
"chaar"/"char") that a speech-to-text engine will produce inconsistently.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum

from app.domain.value_objects.pack_size import UNDEFINED_BULK_UNITS


class QuantityParseKind(StrEnum):
    EXACT = "EXACT"
    HISTORY_REFERENCE = "HISTORY_REFERENCE"
    AMBIGUOUS = "AMBIGUOUS"
    NONE = "NONE"


class HistoryAnchor(StrEnum):
    SAME_AS_LAST = "SAME_AS_LAST"
    MORE_THAN_LAST = "MORE_THAN_LAST"
    LESS_THAN_LAST = "LESS_THAN_LAST"
    MONTHLY_AVERAGE = "MONTHLY_AVERAGE"
    DOUBLE_LAST = "DOUBLE_LAST"


@dataclass(frozen=True, slots=True)
class QuantityParse:
    kind: QuantityParseKind
    raw: str
    count: int | None = None
    unit_token: str | None = None
    multiplier_token: str | None = None
    history_anchor: HistoryAnchor | None = None
    clarification: str | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_actionable(self) -> bool:
        return self.kind is QuantityParseKind.EXACT and self.count is not None

    @property
    def needs_clarification(self) -> bool:
        return self.kind is QuantityParseKind.AMBIGUOUS


# --- numerals -----------------------------------------------------------------
_WORD_NUMBERS: dict[str, int] = {
    # English
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100,
    # Romanised Hindi, with the spelling variants an STT engine produces
    "ek": 1, "eak": 1, "do": 2, "teen": 3, "tin": 3, "char": 4, "chaar": 4,
    "paanch": 5, "panch": 5, "paach": 5, "chhe": 6, "che": 6, "chah": 6, "cheh": 6,
    "saat": 7, "sat": 7, "aath": 8, "ath": 8, "nau": 9,
    "das": 10, "dus": 10, "dash": 10,
    "gyarah": 11, "gyaarah": 11, "egarah": 11,
    "barah": 12, "baarah": 12, "bara": 12,
    "terah": 13, "chaudah": 14, "chodah": 14,
    "pandrah": 15, "pandra": 15, "pandhra": 15,
    "solah": 16, "sola": 16, "satrah": 17, "atharah": 18, "unnis": 19,
    "bees": 20, "bis": 20, "biis": 20,
    "pachchis": 25, "pachees": 25, "paccis": 25,
    "tees": 30, "tis": 30, "chalis": 40, "chaalis": 40,
    "pachas": 50, "pachaas": 50, "pachhas": 50,
    "saath": 60, "sattar": 70, "assi": 80, "nabbe": 90,
    "sau": 100,
    # Devanagari words
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "छः": 6,
    "सात": 7, "आठ": 8, "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12, "तेरह": 13,
    "चौदह": 14, "पंद्रह": 15, "सोलह": 16, "सत्रह": 17, "अठारह": 18, "उन्नीस": 19,
    "बीस": 20, "पच्चीस": 25, "तीस": 30, "चालीस": 40, "पचास": 50, "सौ": 100,
}

# Grouping words: a count of *these* multiplies. "ek dozen" = 12, "do darjan" = 24.
_MULTIPLIER_WORDS: dict[str, int] = {
    "dozen": 12, "dozens": 12, "darjan": 12, "darzan": 12, "दर्जन": 12,
    "pair": 2, "jodi": 2, "jodci": 2,
}
_HALF_WORDS = {"half", "aadha", "adha", "aadhaa", "आधा", "ardh"}

# Vague quantifiers: CS11's "a few more than last time" and its relatives. Matching one
# of these *forces* a clarifying question; no fallback number exists.
_VAGUE_WORDS = {
    "thoda", "thoda sa", "thodi", "thodasa", "kuch", "kuchh", "kuch aur",
    "zyada", "jyada", "jada", "ziyada", "kam", "bahut", "bohot", "bahot",
    "few", "some", "couple", "several", "many", "lots", "more", "less", "extra",
    "little", "bit", "handful", "थोड़ा", "कुछ", "ज्यादा", "ज़्यादा", "कम", "बहुत",
    "usual", "normal", "regular", "jitna", "jaisa", "waise",
}

_HISTORY_PATTERNS: tuple[tuple[re.Pattern[str], HistoryAnchor], ...] = (
    (re.compile(r"\b(double|dugna|duguna|twice)\b", re.I), HistoryAnchor.DOUBLE_LAST),
    (re.compile(r"\b(monthly\s+average|average|mahine\s+ka|monthly)\b", re.I),
     HistoryAnchor.MONTHLY_AVERAGE),
    (re.compile(r"\b(more|zyada|jyada|ziyada|badha|extra|upar)\b.{0,24}"
                r"\b(last\s+time|pichhli?\s+baar|pichle\s+baar|previous|before)\b", re.I),
     HistoryAnchor.MORE_THAN_LAST),
    (re.compile(r"\b(last\s+time|pichhli?\s+baar|pichle\s+baar|previous)\b.{0,24}"
                r"\b(se\s+)?(more|zyada|jyada|ziyada|extra)\b", re.I),
     HistoryAnchor.MORE_THAN_LAST),
    (re.compile(r"\b(less|kam|ghata)\b.{0,24}\b(last\s+time|pichhli?\s+baar|previous)\b", re.I),
     HistoryAnchor.LESS_THAN_LAST),
    (re.compile(r"\b(same|wahi|utna|utni|jitna\s+pichhli|as\s+(?:last|before|usual))\b"
                r".{0,24}\b(last\s+time|pichhli?\s+baar|pichle\s+baar|before|usual)\b", re.I),
     HistoryAnchor.SAME_AS_LAST),
    (re.compile(r"\b(same\s+as\s+(?:last|usual|before)|usual\s+quantity|wahi\s+quantity)\b", re.I),
     HistoryAnchor.SAME_AS_LAST),
    # Reversed word order: "pichhli baar jitna" / "last time ke jitna".
    (re.compile(r"\b(last\s+time|pichhli?\s+baar|pichle\s+baar|previous)\b.{0,16}"
                r"\b(jitna|jitni|utna|utni|wahi|same)\b", re.I),
     HistoryAnchor.SAME_AS_LAST),
)

# Anchors that still do not yield a number even with history in hand: "a few more than
# last time" says the direction but not the amount.
_UNQUANTIFIED_ANCHORS = {
    HistoryAnchor.MORE_THAN_LAST,
    HistoryAnchor.LESS_THAN_LAST,
}

# Hindi imperatives end in a particle that is spelled exactly like a numeral:
# "bhej do" (please send), "de do" (give), "kar do" (do it). The "do" there is not the
# number two. Treating it as one turns "thoda zyada bhej do" -- a vague request that
# must be clarified -- into a confident order for 2 units. So a numeral token is
# ignored when it follows one of these verb stems, or when it ends the utterance.
_VERB_STEMS_BEFORE_PARTICLE = {
    "bhej", "bhejo", "bheje", "bhejna", "bhejiye", "bhijwa", "bhijwao",
    "de", "dena", "dijiye", "dedo", "do", "kar", "karo", "karna", "kijiye",
    "daal", "dal", "dalo", "la", "lao", "le", "lena", "lelo", "bol", "bolo",
    "rakh", "rakho", "bana", "banao", "likh", "likho", "laga", "lagao",
    "hata", "hatao", "badha", "badhao", "ghata", "ghatao", "chhod", "chod",
    "add", "update", "set", "make", "send",
}
# Tokens that are a numeral in isolation but a verb particle in context.
_PARTICLE_AMBIGUOUS_NUMERALS = {"do", "de", "le", "la"}

# Words that signal the retailer is actually asking for stock, as opposed to merely
# using a vague adjective in passing. "thoda" answering "how many?" is a quantity that
# needs clarifying; "stock thoda kam hai" is a remark about their shelf.
_ORDER_CUE_WORDS = {
    "bhej", "bhejo", "bhejna", "bhejiye", "bhijwa", "bhijwao", "de", "dena",
    "dijiye", "dedo", "do", "chahiye", "chaahiye", "chahta", "chahte", "chahiya",
    "mangwa", "mangwao", "order", "send", "want", "need", "give", "add", "karo",
    "lena", "lelo", "bhej_do", "भेज", "दीजिये", "चाहिए",
}

_NUM_TOKEN = re.compile(r"\d+(?:\.\d+)?")
_WORD_TOKEN = re.compile(r"[^\W\d_]+", re.UNICODE)


def _devanagari_digits_to_ascii(text: str) -> str:
    out = []
    for ch in text:
        if ch.isdigit() and not ch.isascii():
            out.append(str(unicodedata.digit(ch)))
        else:
            out.append(ch)
    return "".join(out)


def _tokenise(text: str) -> list[str]:
    normalised = _devanagari_digits_to_ascii(text)
    return re.findall(r"\d+(?:\.\d+)?|[^\W\d_]+", normalised, re.UNICODE)


def _words_to_number(tokens: list[str]) -> int | None:
    """Compose adjacent number words: "bees" -> 20, "pachchis" -> 25, "ek sau" -> 100."""
    total, current, seen = 0, 0, False
    for tok in tokens:
        low = tok.lower()
        if low not in _WORD_NUMBERS:
            return None
        value = _WORD_NUMBERS[low]
        seen = True
        if value == 100:
            current = (current or 1) * 100
        elif value >= 20 and current and current < 20:
            total += current
            current = value
        else:
            current += value
    return (total + current) if seen else None


def states_this_measure(text: str | None, quantity: int, unit: str | None) -> bool:
    """Whether the speaker themselves said this amount in this measurement unit.

    Asked of an agent's tool arguments, not of the retailer's words alone, and that is
    the point. "Saffola Gold 10 litre bhej do" carries the retailer's own figure even
    though ``stated_counts`` rightly skips it -- ten litres is a measurement the unit
    resolver converts into packs, not a count to be used as-is. So a caller that wants
    to know "did this number come from them or from us" cannot ask ``stated_counts``.

    It cannot ask "is there any number here" either. "Parachute 500 ml bhej dijiye"
    also contains a number, and there the five hundred names the pack while the amount
    is genuinely unsaid -- exactly the case a quantity guard exists to catch. The
    question that separates them is whether the pair the agent reported, the number
    *and* its unit, is the pair the retailer actually spoke: ten-litre is in the first
    sentence, one-piece is nowhere in the second.
    """
    if unit is None:
        return False
    if unit.strip().lower() not in _MEASUREMENT_UNITS:
        return False        # a selling unit identifies the SKU; it converts nothing
    tokens = [t.lower() for t in _tokenise(text or "")]
    for index, token in enumerate(tokens[:-1]):
        if tokens[index + 1] not in _MEASUREMENT_UNITS:
            continue
        spoken = _WORD_NUMBERS.get(token)
        if spoken is None and _NUM_TOKEN.fullmatch(token):
            value = float(token)
            spoken = int(value) if value == int(value) else None
        if spoken is not None and spoken == quantity:
            return True
    return False


def stated_counts(text: str | None) -> tuple[int, ...]:
    """Every number in the utterance that could be a count, in the order said.

    A count, not a measurement: "200 ml" names a pack and is skipped, "5 qty" is kept.
    Used to notice that a retailer answered one question with two numbers -- "5 qty aur
    6 qty" -- which is not an amount, however confidently a model picks one of them.
    """
    raw = (text or "").strip()
    if not raw:
        return ()
    tokens = [t.lower() for t in _tokenise(raw)]
    blocked = _blocked_numeral_indices(tokens)

    counts: list[int] = []
    for index, token in enumerate(tokens):
        if index in blocked or not _NUM_TOKEN.fullmatch(token):
            continue
        following = index + 1
        if following < len(tokens) and tokens[following] in _MEASUREMENT_UNITS:
            continue        # a pack size, not a count
        value = float(token)
        if value == int(value) and value > 0:
            counts.append(int(value))
    return tuple(counts)


def parse_quantity(text: str | None) -> QuantityParse:
    """Classify the quantity in a single retailer utterance fragment."""
    raw = (text or "").strip()
    if not raw:
        return QuantityParse(kind=QuantityParseKind.NONE, raw=raw)

    lowered = _devanagari_digits_to_ascii(raw).lower()
    tokens = _tokenise(raw)
    lower_tokens = [t.lower() for t in tokens]
    blocked = _blocked_numeral_indices(lower_tokens)
    numeral_tokens = [
        ("" if i in blocked else t) for i, t in enumerate(lower_tokens)
    ]

    # --- history anchors (checked before vague words: "same as last time" contains
    #     "usual"/"same" which would otherwise read as merely vague) ---------------
    anchor: HistoryAnchor | None = None
    for pattern, found in _HISTORY_PATTERNS:
        if pattern.search(lowered):
            anchor = found
            break

    multiplier_token = next((t for t in lower_tokens if t in _MULTIPLIER_WORDS), None)
    has_order_cue = any(t in _ORDER_CUE_WORDS for t in lower_tokens)
    content_tokens = [t for t in lower_tokens if t not in _ORDER_CUE_WORDS]
    # The count is located first, because which unit the retailer meant depends on
    # which number is the count.
    count_index = _pick_count_index(numeral_tokens)
    unit_token = _find_unit_token(lower_tokens, count_index)

    # A number that only names a pack size is not a quantity. "Parachute 500 ml thoda
    # zyada bhej do" states no amount at all, and reading the 500 as one would turn a
    # vague request into a silent order for a single pack -- precisely the inference
    # CS11 forbids. When every number in the phrase is glued to a measurement and the
    # retailer qualified the amount in words, there is no count to find.
    #
    # "10 litre Saffola Gold" is untouched: no vague word, so the measurement is the
    # quantity and the unit resolver converts it to packs.
    # The same applies when the quantity is anchored on history: "Livon Serum 50 ml
    # same as last time" states a pack, not a count. Reading the 50 as the quantity
    # would silently order one 50 ml bottle instead of the 33 they took last time.
    if (
        count_index is not None
        and _is_pack_measurement(numeral_tokens, count_index)
        and (anchor is not None or any(token in _VAGUE_WORDS for token in lower_tokens))
    ):
        count_index = None
        numeral_tokens = [
            token for index, token in enumerate(numeral_tokens)
            if not (token and _NUM_TOKEN.fullmatch(token))
        ]

    # --- explicit digits ---------------------------------------------------
    digits = [t for t in numeral_tokens if t and _NUM_TOKEN.fullmatch(t)]
    numeric: int | None = None
    notes: list[str] = []

    if digits:
        candidate = numeral_tokens[count_index] if count_index is not None else None
        if candidate is not None:
            value = float(candidate)
            if value != int(value):
                return QuantityParse(
                    kind=QuantityParseKind.AMBIGUOUS, raw=raw, unit_token=unit_token,
                    clarification="That came through as a fraction. How many whole units would you like?",
                    notes=("FRACTIONAL_COUNT",),
                )
            numeric = int(value)

    # --- number words ------------------------------------------------------
    if numeric is None:
        word_run: list[str] = []
        for tok in numeral_tokens:
            if tok and tok in _WORD_NUMBERS:
                word_run.append(tok)
            elif word_run:
                break
        if word_run:
            numeric = _words_to_number(word_run)

    # --- half a dozen ------------------------------------------------------
    if multiplier_token and any(t in _HALF_WORDS for t in lower_tokens):
        base = _MULTIPLIER_WORDS[multiplier_token]
        if base % 2 == 0:
            return QuantityParse(
                kind=QuantityParseKind.EXACT, raw=raw, count=base // 2,
                unit_token=unit_token, multiplier_token=multiplier_token,
                notes=("HALF_MULTIPLIER", f"half {multiplier_token} = {base // 2}"),
            )

    # --- apply grouping multiplier ----------------------------------------
    if multiplier_token:
        base = _MULTIPLIER_WORDS[multiplier_token]
        groups = numeric if numeric is not None else 1
        return QuantityParse(
            kind=QuantityParseKind.EXACT, raw=raw, count=groups * base,
            unit_token=unit_token, multiplier_token=multiplier_token,
            notes=("MULTIPLIER", f"{groups} x {multiplier_token} ({base}) = {groups * base}"),
        )

    # --- vague wording -----------------------------------------------------
    vague_hit = next((t for t in lower_tokens if t in _VAGUE_WORDS), None)

    if anchor in _UNQUANTIFIED_ANCHORS:
        # Direction without magnitude. Even with purchase history this is not a number.
        return QuantityParse(
            kind=QuantityParseKind.AMBIGUOUS, raw=raw, unit_token=unit_token,
            history_anchor=anchor,
            clarification="How many exactly would you like this time?",
            notes=("ANCHOR_WITHOUT_MAGNITUDE", anchor.value),
        )

    if numeric is not None and numeric > 0:
        if vague_hit and anchor is None and not _digit_is_adjacent_to_unit(lowered):
            notes.append(f"VAGUE_WORD_PRESENT:{vague_hit}")
        return QuantityParse(
            kind=QuantityParseKind.EXACT, raw=raw, count=numeric,
            unit_token=unit_token, history_anchor=anchor, notes=tuple(notes),
        )

    if anchor is not None:
        # "same as last time", "double of last time", "monthly average" -- a number the
        # service can look up in Purchase_History.
        return QuantityParse(
            kind=QuantityParseKind.HISTORY_REFERENCE, raw=raw, unit_token=unit_token,
            history_anchor=anchor, notes=("RESOLVE_FROM_HISTORY", anchor.value),
        )

    if vague_hit:
        # Only a quantity question if the retailer was actually asking for stock.
        # "Parachute ka stock thoda kam hai" is a remark about their shelf, not an
        # order for an unspecified amount, and answering it with "how many units
        # exactly?" would be a non-sequitur -- the opening line of the challenge's own
        # illustrative call is exactly this sentence.
        quantity_was_requested = (
            has_order_cue
            or unit_token is not None
            or anchor is not None
            or len(content_tokens) <= 2
        )
        if quantity_was_requested:
            return QuantityParse(
                kind=QuantityParseKind.AMBIGUOUS, raw=raw, unit_token=unit_token,
                clarification="How many units would you like exactly?",
                notes=("VAGUE_QUANTIFIER", vague_hit),
            )
        return QuantityParse(
            kind=QuantityParseKind.NONE, raw=raw, unit_token=unit_token,
            notes=("VAGUE_WORD_NOT_A_QUANTITY", vague_hit),
        )

    if numeric == 0:
        return QuantityParse(
            kind=QuantityParseKind.AMBIGUOUS, raw=raw, unit_token=unit_token,
            clarification="Did you mean you do not need any of this one?",
            notes=("ZERO_QUANTITY",),
        )

    return QuantityParse(kind=QuantityParseKind.NONE, raw=raw, unit_token=unit_token)


# Units that measure rather than count. The distinction matters in two places: which
# number in a phrase is the quantity, and whether a pack family needs widening so a
# measured amount can be converted into packs.
MEASUREMENT_UNITS = frozenset({
    "ml", "mls", "litre", "litres", "liter", "liters", "l", "ltr", "lt",
    "g", "gm", "gms", "gram", "grams", "kg", "kgs", "kilo", "kilos", "kilogram",
})
_MEASUREMENT_UNITS = MEASUREMENT_UNITS   # internal alias, kept for readability below


def _known_units() -> set[str]:
    from app.domain.value_objects.pack_size import SELLING_UNIT_SYNONYMS

    known: set[str] = set(UNDEFINED_BULK_UNITS)
    for synonyms in SELLING_UNIT_SYNONYMS.values():
        known.update(s.strip() for s in synonyms)
    known.update(_MEASUREMENT_UNITS)
    return known


def _find_unit_token(lower_tokens: list[str], count_index: int | None = None) -> str | None:
    """The unit word that belongs to the count, so UnitResolver can interpret it.

    Position matters, which is why this needs the count's index. "Parachute 500 ml ka
    12 piece bhej do" contains two units, and taking the first one would read the
    order as twelve millilitres. The unit that belongs to a count is the one beside
    it, so the search starts there and only then widens.

    When the count's own neighbourhood names no unit, a countable unit anywhere in the
    phrase is preferred over a measurement, because a measurement is far more likely to
    be part of a pack size the retailer was identifying rather than a quantity.
    """
    known = _known_units()

    if count_index is not None:
        # Looking forward first, with two tokens of slack to absorb Hindi's
        # intervening particles ("12 ke packet").
        for offset in (1, 2):
            index = count_index + offset
            if 0 <= index < len(lower_tokens) and lower_tokens[index] in known:
                return lower_tokens[index]

        # Looking back accepts only a countable unit. A measurement sitting just
        # before a number belongs to the number before it, not after: in "Parachute
        # 500 ml 15 kar do" the "ml" is part of the pack size, and reading it as the
        # unit for 15 turns an order for 15 bottles into 15 millilitres.
        previous = count_index - 1
        if (
            previous >= 0
            and lower_tokens[previous] in known
            and lower_tokens[previous] not in _MEASUREMENT_UNITS
        ):
            return lower_tokens[previous]

    countable = [
        token for token in lower_tokens
        if token in known and token not in _MEASUREMENT_UNITS
    ]
    if countable:
        return countable[0]

    for index, token in enumerate(lower_tokens):
        if token not in known:
            continue
        if token in _MEASUREMENT_UNITS and _belongs_to_another_number(
            lower_tokens, index, count_index
        ):
            # This measurement is some other number's, so it is not this count's unit.
            # Reporting none is right: "Parachute 500 ml 15 kar do" asks for 15 of
            # whatever the 500 ml pack is, not for 15 millilitres.
            continue
        return token
    return None


def _belongs_to_another_number(
    lower_tokens: list[str], unit_index: int, count_index: int | None
) -> bool:
    """Whether a measurement unit is attached to a number other than the count."""
    previous = unit_index - 1
    if previous < 0 or not _NUM_TOKEN.fullmatch(lower_tokens[previous] or ""):
        return False
    return previous != count_index


def _pick_count_index(lower_tokens: list[str]) -> int | None:
    """Choose which number in the phrase is the *count*.

    Retailers routinely name a pack and a count in one breath: "500 ml ke 15 pieces".
    The pack figure is immediately followed by a measurement unit, so the count is the
    number that is not. Falls back to the last number, which is where Hindi word order
    ("<pack> ke <count>") puts it.
    """
    numeric_positions = [i for i, t in enumerate(lower_tokens) if _NUM_TOKEN.fullmatch(t)]
    if not numeric_positions:
        return None
    standalone = [
        i for i in numeric_positions
        if not (i + 1 < len(lower_tokens) and lower_tokens[i + 1] in _MEASUREMENT_UNITS)
    ]
    return standalone[-1] if standalone else numeric_positions[-1]


def _is_pack_measurement(lower_tokens: list[str], index: int) -> bool:
    """Whether the number at ``index`` is glued to a measurement unit.

    "500 ml" is a pack size being named; "12 piece" is an amount being ordered.
    """
    following = index + 1
    return (
        following < len(lower_tokens)
        and lower_tokens[following] in _MEASUREMENT_UNITS
    )


def _digit_is_adjacent_to_unit(lowered: str) -> bool:
    return bool(re.search(r"\d+\s*(?:piece|pieces|pc|pcs|pack|packs|sachet|sachets|"
                          r"box|boxes|unit|units|bottle|bottles)\b", lowered))


def _blocked_numeral_indices(lower_tokens: list[str]) -> set[int]:
    """Indices of numeral-looking tokens that are really Hindi verb particles."""
    blocked: set[int] = set()
    last = len(lower_tokens) - 1
    for i, tok in enumerate(lower_tokens):
        if tok not in _PARTICLE_AMBIGUOUS_NUMERALS:
            continue
        prev = lower_tokens[i - 1] if i > 0 else None
        if prev in _VERB_STEMS_BEFORE_PARTICLE:
            blocked.add(i)
        elif i == last and last > 0:
            # Utterance-final "do" is the imperative, not a dangling "two".
            blocked.add(i)
    return blocked
