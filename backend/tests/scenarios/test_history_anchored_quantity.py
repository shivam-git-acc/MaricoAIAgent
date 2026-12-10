"""\"Pichhli baar jitna bhej do.\"

One of the commonest things a retailer says, and a precise instruction rather than a
vague one: the number exists, in their own purchase record. Three things have to be true
at once for it to be handled honestly.

The number must come from the data, not from a guess. It must be **said back**, with
where it came from, because the retailer never heard it -- agreeing to a quantity you
were not told is not agreement. And a direction without a magnitude ("thoda zyada
pichhli baar se") must still produce a question, because there is no number in the data
for "a bit more".

R043's own history is used throughout rather than seeded values: Saffola Masala Oats
last ordered 20, Livon Serum 50 ml last ordered 33, Saffola Oats 1 kg averages 10 a
month.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.usefixtures("imported")

RETAILER = "R043"
MASALA_OATS = "P011"      # last order 20 sachets
LIVON_50 = "P013"         # last order 33 pieces
PEANUT_BUTTER = "P020"    # monthly average 28, 124 units at D005
OATS_1KG = "P010"         # monthly average 10 -- and out of stock at D005
PARACHUTE_500 = "P001"    # in the catalogue, NOT in R043's history


async def opened(caller):
    await caller.start(RETAILER)
    await caller.says("haan main hi bol raha hoon")
    return caller


class TestTheNumberComesFromTheirOwnHistory:
    async def test_same_as_last_time_uses_the_last_order_quantity(self, caller):
        await opened(caller)
        await caller.says("Livon Serum 50 ml same as last time")

        order = await caller.order()
        assert order.line_for(LIVON_50).quantity_units == 33

    async def test_a_pack_size_in_the_same_sentence_is_not_the_quantity(self, caller):
        """"Livon Serum 50 ml same as last time" names a pack and anchors a quantity.
        Reading the 50 as the count would order one bottle instead of thirty-three."""
        await opened(caller)
        await caller.says("Livon Serum 50 ml same as last time")

        order = await caller.order()
        assert order.line_for(LIVON_50).quantity_units != 1

    async def test_double_doubles_the_last_order(self, caller):
        await opened(caller)
        await caller.says("Saffola Masala Oats double bhej do")

        order = await caller.order()
        assert order.line_for(MASALA_OATS).quantity_units == 40

    async def test_monthly_average_uses_the_monthly_average(self, caller):
        await opened(caller)
        await caller.says("Saffola Peanut Butter mahine ka average bhej do")

        order = await caller.order()
        assert order.line_for(PEANUT_BUTTER).quantity_units == 28

    async def test_an_anchored_quantity_is_still_subject_to_stock(self, caller):
        """Saffola Oats 1 kg is genuinely out of stock at D005. A quantity derived
        from history is a quantity like any other: it does not bypass inventory."""
        await opened(caller)
        turn = await caller.says("Saffola Oats 1 kg mahine ka average bhej do")

        order = await caller.order()
        assert order is None or order.line_for(OATS_1KG) is None
        assert "out of stock" in turn.reply_text.lower()


class TestTheRetailerIsToldTheNumber:
    async def test_the_quantity_and_its_source_are_said_aloud(self, caller):
        await opened(caller)
        turn = await caller.says("Livon Serum 50 ml same as last time")

        assert "33" in turn.reply_text
        assert "pichhli baar" in turn.reply_text.lower()

    async def test_a_doubling_names_the_figure_it_doubled(self, caller):
        await opened(caller)
        turn = await caller.says("Saffola Masala Oats double bhej do")

        assert "40" in turn.reply_text
        assert "20" in turn.reply_text, "they hear what it was doubled from"

    async def test_the_source_is_said_in_the_call_language_not_english(self, caller):
        """An English clause inside a Hindi sentence is what a template sounds like.
        The anchor phrase is a real sentence in the language being spoken."""
        await opened(caller)
        turn = await caller.says("Saffola Masala Oats double bhej do")

        assert "double the last order" not in turn.reply_text
        assert "same as the last order" not in turn.reply_text


class TestWhenThereIsNoNumberToFind:
    async def test_a_sku_with_no_history_produces_a_question(self, caller):
        """R043 has never bought Parachute 500 ml, so there is nothing to be the same
        as. The agent asks rather than inventing a plausible number."""
        await opened(caller)
        turn = await caller.says("Parachute 500 ml pichhli baar jitna bhej do")

        order = await caller.order()
        assert order is None or order.line_for(PARACHUTE_500) is None
        assert "?" in turn.reply_text

    async def test_a_direction_without_a_magnitude_still_asks(self, caller):
        """CS11. "A bit more than last time" names no quantity, and the last order is
        not an answer to it."""
        await opened(caller)
        turn = await caller.says("Livon Serum thoda zyada pichhli baar se bhej do")

        order = await caller.order()
        assert order is None or order.line_for(LIVON_50) is None
        assert "?" in turn.reply_text

    async def test_history_is_not_consulted_before_identity_is_confirmed(self, caller):
        """Past quantities are account data. Before identity is confirmed they are not
        available, so an anchored quantity cannot resolve -- which is correct."""
        await caller.start(RETAILER)
        turn = await caller.says("Livon Serum 50 ml same as last time")

        order = await caller.order()
        assert order is None or not order.lines
        assert "33" not in turn.reply_text
