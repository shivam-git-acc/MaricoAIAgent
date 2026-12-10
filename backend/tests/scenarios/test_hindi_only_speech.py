"""A Hindi call should not contain English service prose.

Brand names, pack sizes and units stay in Latin script -- "Parachute", "500 ml",
"sachet", "Rs 2,112" -- because that is how the trade says them. What must never reach
the retailer is the *service layer's* own English: a question written for a developer, a
distributor code, an internal rule name, or an explanation of which pack the resolver
preferred.

Those strings exist and are useful; they belong in the log and in the operator's tool
trace. This suite is the guard that they stay there. It covers one utterance per refusal
path, because each path has its own sentence and each one was English at some point
during the build.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.usefixtures("imported")

RETAILER = "R043"          # Delhi, D005, Hindi
OTHER_RETAILER = "R079"    # Patna, D008, Hindi -- Saffola Gold 1 litre in stock

# Phrases that only ever come from the service layer or the unit resolver. Any of these
# in a reply means an internal string reached the retailer.
FORBIDDEN = (
    "did you mean",
    "shall i put down",
    "would you like",
    "how many units",
    "which product",
    "which pack did you mean",
    "is out of stock at",
    "stated directly",
    "selling unit",
    "alternative:",
    "matches the unit stated",
    "that pack is exactly",
    "quantity is anchored",
    "anchored on history",
    "could not",
    "i could not find",
    "d005",
    "d008",
    "ambiguous",
    "insufficient",
    "error",
)


def assert_sayable(text: str) -> None:
    lowered = text.lower()
    leaked = [phrase for phrase in FORBIDDEN if phrase in lowered]
    assert not leaked, f"internal English reached the retailer: {leaked} in {text!r}"


async def opened(caller, retailer: str = RETAILER):
    await caller.start(retailer)
    await caller.says("haan main hi bol raha hoon")
    return caller


class TestEveryRefusalPathSpeaksHindi:
    @pytest.mark.parametrize("utterance", [
        "Parachute Coconut Oil bhej do, 12 piece",      # several packs of one product
        "Parachute 200 ml ka 12 piece bhej do",         # several products, one pack
        "Saffola Gold 1 litre ka 5 pack bhej do",       # out of stock at D005
        "Parachute 1 litre ka 50 piece bhejo",          # above available stock
        "Parachute 500 ml ke 2 box bhej do",            # no box configuration exists
        "Parachute 500 ml thoda zyada bhej do",         # vague quantity
        "Parachute 500 ml pichhli baar jitna bhej do",  # anchored, but no history
        "kuch bhej do",                                 # no product at all
    ])
    async def test_the_refusal_is_sayable(self, caller, utterance: str) -> None:
        await opened(caller)
        turn = await caller.says(utterance)
        assert turn.reply_text, "the agent said nothing at all"
        assert_sayable(turn.reply_text)


class TestEverySuccessPathSpeaksHindi:
    @pytest.mark.parametrize("utterance", [
        "Parachute Coconut Oil 500 ml ka 12 piece bhej do",
        "Saffola Masala Oats ke 2 darjan bhej do",          # dozen conversion
        "Saffola Masala Oats double bhej do",               # anchored on history
        "Livon Serum 50 ml same as last time",              # anchored, pack stated
    ])
    async def test_the_confirmation_is_sayable(self, caller, utterance: str) -> None:
        await opened(caller)
        turn = await caller.says(utterance)
        assert turn.reply_text
        assert_sayable(turn.reply_text)

    async def test_a_measured_conversion_is_said_as_arithmetic(self, caller) -> None:
        """The retailer hears the conversion that was applied to their words, as
        numbers -- not an English account of which pack the resolver preferred."""
        await opened(caller, OTHER_RETAILER)
        turn = await caller.says("Saffola Gold 10 litre bhej do")

        assert "10" in turn.reply_text
        assert_sayable(turn.reply_text)


class TestTheWholeCallSpeaksHindi:
    async def test_a_complete_order_call_leaks_nothing(self, caller) -> None:
        await opened(caller)
        for utterance in (
            "Parachute Coconut Oil 500 ml ka 12 piece bhej do",
            "Saffola Gold 1 litre bhi chahiye, 5 pack",
            "theek hai, chhodo",
            "bas itna hi",
            "haan ji theek hai",
        ):
            turn = await caller.says(utterance)
            if turn.reply_text:
                assert_sayable(turn.reply_text)

    async def test_an_english_call_is_unaffected(self, caller) -> None:
        """The guard is about *service* English, not about English. A retailer who asks
        for English gets English, and the same internal strings must still not leak."""
        await opened(caller)
        await caller.says("can you speak in English please")
        turn = await caller.says("send me 12 pieces of Parachute Coconut Oil 500 ml")

        assert turn.reply_text
        assert_sayable(turn.reply_text)
