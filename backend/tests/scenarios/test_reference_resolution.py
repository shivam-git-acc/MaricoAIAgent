"""What "13 kar do" refers to, and what a bare "haan" means.

Neither of these is one of the nineteen scenarios, and both are the kind of thing an
undisclosed scenario runs straight into: a retailer answers the question the agent just
asked, elliptically, with no product named, because on a real call that is how people
speak.

Getting the referent wrong is not a cosmetic failure. The first test below once put
thirteen units on the wrong line -- silently, at a different price, under a quantity the
retailer had never said about that product. These assertions exist so that cannot
regress.
"""

from __future__ import annotations

import pytest

from app.domain.enums import ConversationStatus, OrderStatus

pytestmark = pytest.mark.usefixtures("imported")

RETAILER = "R043"                # Sai Kirana Store, Delhi, D005
PARACHUTE_500 = "P001"           # 125 units at D005
PARACHUTE_1L = "P003"            # 13 units at D005 -- low stock
SAFFOLA_GOLD_1L = "P006"         # 0 units at D005 -- out of stock


class TestABareQuantityAnswersTheQuestionAsked:
    async def test_it_adds_the_refused_line_rather_than_editing_another(self, caller):
        """The refused product was never in the cart, so the answer has to add it."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml ka 12 piece bhej do")

        refusal = await caller.says("Parachute 1 litre ka 50 piece bhejo")
        assert "13" in refusal.reply_text, "the true availability is stated"

        await caller.says("theek hai, 13 kar do")

        order = await caller.order()
        lines = {line.sku_id: line.quantity_units for line in order.lines}
        assert lines == {PARACHUTE_500: 12, PARACHUTE_1L: 13}

    async def test_the_quantity_the_retailer_already_gave_is_not_overwritten(self, caller):
        """The 500 ml line was settled at 12 and is not what the question was about."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml ka 12 piece bhej do")
        await caller.says("Parachute 1 litre ka 50 piece bhejo")
        await caller.says("13 kar do")

        order = await caller.order()
        assert order.line_for(PARACHUTE_500).quantity_units == 12

    async def test_the_subject_does_not_survive_into_a_later_turn(self, caller):
        """A conversational referent lasts one turn. Carrying it further would have a
        quantity mentioned much later land on a product nobody is discussing."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 1 litre ka 50 piece bhejo")
        await caller.says("theek hai, 13 kar do")

        session = await caller.session()
        assert session.pending_subject_sku is None

    async def test_an_out_of_stock_refusal_leaves_nothing_to_amend(self, caller):
        """Saffola Gold is genuinely out of stock at D005, so there is no quantity the
        retailer could name that would make the line orderable. The agent must not
        quietly put it in at some other number."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Saffola Gold 1 litre ka 5 pack bhej do")
        await caller.says("theek hai, 3 kar do")

        order = await caller.order()
        skus = {line.sku_id for line in (order.lines if order else ())}
        assert SAFFOLA_GOLD_1L not in skus


class TestABareYesWithAnOrderOnTheTable:
    async def test_it_produces_a_read_back_not_a_confused_reply(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml ka 12 piece bhej do")

        await caller.says("haan confirm")
        # The call owes them one product outside their basket before it may read the
        # order back. They decline it, and the read-back is the next thing they hear.
        turn = await caller.declines_the_suggestions()

        assert "2,112" in turn.reply_text, "the total is read back"
        session = await caller.session()
        assert session.status is ConversationStatus.AWAITING_ORDER_CONFIRMATION

    async def test_it_does_not_place_the_order_by_itself(self, caller):
        """A read-back asks; it does not place. Consent still has to be given to the
        read-back itself, or a single "haan" would be both the question and the answer.
        """
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml ka 12 piece bhej do")
        await caller.says("haan confirm")
        await caller.declines_the_suggestions()

        order = await caller.order()
        assert order.status is OrderStatus.PENDING_CONFIRMATION
        assert order.submitted_at is None

    async def test_a_yes_to_the_read_back_places_it(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml ka 12 piece bhej do")
        await caller.says("haan confirm")
        await caller.declines_the_suggestions()
        await caller.says("haan ji theek hai")

        session = await caller.session()
        assert session.status is ConversationStatus.COMPLETED

        placed = await caller.services.order_repository.get(session.current_order_id)
        assert placed.status is OrderStatus.SUBMITTED
        assert placed.submitted_at is not None
        assert placed.line_for(PARACHUTE_500).quantity_units == 12

    async def test_a_bare_yes_with_an_empty_cart_places_nothing(self, caller):
        """Nothing to agree to. The agent has to carry on selling, not invent an order."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("haan theek hai")

        order = await caller.order()
        assert order is None or not order.lines


class TestAnAmendmentAfterTheReadBack:
    """Changing a line after the read-back voids the agreement, and the retailer has to
    hear the whole revised order before their next yes counts.

    The failure this guards against is subtle and bad: the agent says "noted, 15", the
    retailer says "haan", and an order is placed at a total the retailer was never told.
    The consent is technically bound to the right version, which is exactly what makes
    it dangerous -- the invariant holds while the conversation misleads.
    """

    async def test_the_whole_order_is_read_back_again(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute Coconut Oil 500 ml ka 12 piece bhej do")
        await caller.says("bas itna hi")
        first = await caller.declines_the_suggestions()
        assert "2,112" in first.reply_text

        revised = await caller.says("nahi, 15 kar do")

        assert "15" in revised.reply_text
        assert "2,640" in revised.reply_text, "they hear the new total, not just the qty"
        assert "?" in revised.reply_text, "and are asked again"

    async def test_the_order_version_changes_with_the_quantity(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute Coconut Oil 500 ml ka 12 piece bhej do")
        await caller.says("bas itna hi")
        await caller.declines_the_suggestions()
        before = (await caller.order()).snapshot_hash.value

        await caller.says("nahi, 15 kar do")
        after = (await caller.order()).snapshot_hash.value

        assert before != after

    async def test_the_earlier_agreement_does_not_carry_over(self, caller):
        """A yes given to the 12-piece order must not place the 15-piece one."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute Coconut Oil 500 ml ka 12 piece bhej do")
        await caller.says("bas itna hi")
        await caller.declines_the_suggestions()
        await caller.says("haan ji theek hai")          # agrees to 12

        session = await caller.session()
        assert session.status is ConversationStatus.COMPLETED, "the 12 was placed"

        placed = await caller.services.order_repository.get(session.current_order_id)
        assert placed.line_for(PARACHUTE_500).quantity_units == 12


class TestACountSaidOnceForSeveralProducts:
    """"X aur Y dono ki 5 qty" -- one number, two products.

    The number lands at the end of the sentence, so splitting on "aur" leaves the first
    product with no count at all. Its only number is then the pack size in its own name
    ("200 ml"), and reading that as the quantity put one bottle in the order when five
    were asked for -- quietly, with a read-back that sounded plausible.
    """

    async def test_the_count_reaches_both_products(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml aur Saffola Oats 500 g dono ki 5 qty bhej do")

        order = await caller.order()
        lines = {line.sku_id: line.quantity_units for line in order.lines}
        assert lines == {PARACHUTE_500: 5, "P009": 5}

    async def test_the_pack_size_in_the_product_name_is_not_read_as_the_count(self, caller):
        """The regression this class exists for: the first product's only number is the
        pack size in its own name, and it was being taken as the quantity."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Livon Serum 50 ml aur Saffola Honey 500 g dono ki 4 qty bhej do")

        order = await caller.order()
        assert order.line_for("P013").quantity_units == 4, "not one 50 ml bottle"
        assert order.line_for("P019").quantity_units == 4

    async def test_without_the_word_the_count_stays_where_it_was_said(self, caller):
        """No "dono": the five belongs to the Saffola alone. Spreading it would invent
        an order for four more bottles of something they did not ask for."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml ka 12 piece aur Saffola Oats 500 g ka 5 piece")

        order = await caller.order()
        lines = {line.sku_id: line.quantity_units for line in order.lines}
        assert lines == {PARACHUTE_500: 12, "P009": 5}


class TestTheAgentAlwaysLeavesSomethingToAnswer:
    async def test_an_acknowledgement_ends_with_a_question(self, caller):
        """A line that only acknowledges hands the call back to a shopkeeper with no
        idea whether the agent is waiting for them or has stopped. On a phone line that
        silence is the end of the call."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        turn = await caller.says("Parachute 500 ml ka 12 piece bhej do")

        assert "?" in turn.reply_text, turn.reply_text

    async def test_a_refusal_is_not_given_a_second_question(self, caller):
        """A refusal already asks something specific. Appending the generic prompt
        would have the agent ask two questions at once."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        turn = await caller.says("Saffola Gold 1 litre ka 5 pack bhej do")

        assert turn.reply_text.count("?") == 1, turn.reply_text


class TestABareQuantityDuringTheReadBack:
    async def test_it_corrects_the_only_line(self, caller):
        """"6 piece", said while the order is being read back, is a correction. There
        is one line, so there is one thing it can mean -- and answering "I did not
        understand" to a number the retailer just gave neither takes the correction nor
        leaves the agreed quantity safely alone."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml ka 12 piece bhej do")
        await caller.says("bas itna hi, confirm karo")
        await caller.declines_the_suggestions()

        turn = await caller.says("6 piece")

        order = await caller.order()
        assert order.line_for(PARACHUTE_500).quantity_units == 6
        assert "6" in turn.reply_text, "the revised order is read back, not assumed"

    async def test_the_earlier_agreement_does_not_survive_it(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml ka 12 piece bhej do")
        await caller.says("bas itna hi, confirm karo")
        await caller.declines_the_suggestions()
        await caller.says("6 piece")

        order = await caller.order()
        assert order.status is OrderStatus.PENDING_CONFIRMATION
        assert not order.has_valid_confirmation
