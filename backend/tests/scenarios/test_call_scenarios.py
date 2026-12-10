"""All nineteen Call_Scenarios rows, asserted against the sheet's own Pass_Criteria.

Three of these nineteen are drawn at random for the live assessment, so none of them is
optional and none is special-cased in the agent. Each test drives a whole call through
the real service graph against real PostgreSQL, with the deterministic agent and no LLM.

Where a scenario needs a particular data condition -- a genuinely out-of-stock SKU, a
real do-not-call flag -- the test uses a retailer from the workbook where that condition
actually holds, rather than seeding one. R043 (Sai Kirana Store, Delhi, distributor
D005) has Saffola Gold out of stock and Parachute 1 litre down to 13 units; R001
(Sharma Traders) genuinely carries the do-not-call flag.
"""

from __future__ import annotations

import pytest

from app.domain.enums import CallOutcome, ConversationStatus, Language, OrderStatus
from app.domain.exceptions import RetailerNotCallable

pytestmark = pytest.mark.usefixtures("imported")

HINDI_RETAILER = "R043"          # Sai Kirana Store, Delhi, D005
SECOND_RETAILER = "R079"         # Om Provision Store, Patna, D008
DNC_RETAILER = "R001"            # Sharma Traders, Jaipur -- Do_Not_Call_Flag = Yes

PARACHUTE_500 = "P001"           # 125 units at D005
PARACHUTE_1L = "P003"            # 13 units at D005 -- low stock
SAFFOLA_GOLD_1L = "P006"         # 0 units at D005 -- out of stock


async def place_order(caller, utterance: str = "Parachute 500 ml ka 12 piece bhej do"):
    """Get a call as far as a read-back, which most scenarios need as a starting point.

    Two turns, not one, because the order cannot be read back until the call has put a
    product the retailer does not stock to them -- the assortment gate in ToolPolicy.
    Turning that offer down is what every one of these scenarios does, and it is what a
    real call does too: the cross-sell is asked once and the order proceeds either way.
    """
    await caller.start(HINDI_RETAILER)
    await caller.says("haan main hi bol raha hoon")
    await caller.says(utterance)
    await caller.says("bas itna hi")
    return await caller.declines_the_suggestions()


class TestCS01InterestedRetailer:
    """Capture SKU and quantity, validate stock, read back, obtain confirmation.

    Pass criteria: order accurately captured.
    """

    async def test_order_is_captured_read_back_and_placed(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan main hi bol raha hoon")

        added = await caller.says(
            "Parachute 500 ml ka stock kam hai, 12 piece bhej do"
        )
        order = await caller.order()
        assert order is not None
        line = order.line_for(PARACHUTE_500)
        assert line is not None, f"no Parachute 500 ml line; said: {added.reply_text}"
        assert line.quantity_units == 12

        # The call works through its ranked suggestions before it may read the order
        # back. They turn each one down, and the read-back follows the last of them.
        await caller.says("bas itna hi")
        readback = await caller.declines_the_suggestions()
        session = await caller.session()
        assert session.status is ConversationStatus.AWAITING_ORDER_CONFIRMATION
        assert "12" in readback.reply_text

        placed = await caller.says("haan theek hai")
        order = await caller.services.orders.get(order.order_id)
        assert order.status is OrderStatus.SUBMITTED
        assert order.line_for(PARACHUTE_500).quantity_units == 12
        assert order.order_id in placed.reply_text

    async def test_the_order_is_priced_from_the_catalogue(self, caller):
        """Pass criteria is accuracy, and a line price the agent chose is not accurate."""
        await place_order(caller)
        await caller.says("haan theek hai")

        order = await caller.order() or await caller.services.orders.get(
            (await caller.session()).current_order_id
        )
        product = await caller.services.catalog.get(PARACHUTE_500)
        line = order.line_for(PARACHUTE_500)
        assert line.unit_price == product.billing_price
        assert line.line_total.paise == product.billing_price.paise * 12


class TestCS02BusyRetailer:
    """Acknowledge, record callback preference, do not push an order.

    Pass criteria: callback task created; no order.
    """

    async def test_callback_is_recorded_and_no_order_is_created(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        turn = await caller.says("abhi main busy hoon, 5 baje ke baad call karo")

        tasks = await caller.services.callbacks.list()
        assert len(tasks) == 1
        assert tasks[0].requested_time is not None
        assert tasks[0].requested_time.hour == 17

        assert await caller.order() is None
        session = await caller.session()
        assert session.outcome is CallOutcome.CALLBACK_SCHEDULED
        assert "5" in turn.reply_text or "17" in turn.reply_text

    async def test_no_pitch_follows_the_callback(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        turn = await caller.says("busy hoon, baad mein call karna")
        # A recommendation after a deferral is the pushiness the scenario forbids.
        assert "get_recommendations" not in [
            result.name for result in turn.tool_results
        ]


class TestCS03OutOfStockSku:
    """Explain unavailability; offer an alternative only if relevant, without pressure.

    Pass criteria: no unavailable SKU in the order.
    """

    async def test_an_out_of_stock_sku_never_enters_the_order(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        turn = await caller.says("Saffola Gold 1 litre ka 10 piece bhej do")

        order = await caller.order()
        assert order is None or order.line_for(SAFFOLA_GOLD_1L) is None
        assert turn.reply_text, "the retailer must be told why it was not added"

    async def test_availability_was_checked_rather_than_assumed(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("Saffola Gold 1 litre 10 piece bhejo")

        trace = await caller.trace()
        attempts = [
            event for event in trace if event["tool_name"] == "add_order_item"
        ]
        assert attempts, "no attempt to add the line was recorded"

        # The tool call itself succeeds -- it ran and answered. What it refused is the
        # line, and the recorded result says so, which is what makes it checkable that
        # the refusal came from an inventory reading rather than from the agent's own
        # judgement.
        summary = attempts[-1]["result_summary"]
        assert '"added":false' in summary.replace(" ", "")
        assert "OUT_OF_STOCK" in summary or "STOCK" in summary

        checked = [
            event for event in trace
            if event["tool_name"] in {"add_order_item", "check_inventory"}
        ]
        assert checked, "availability was asserted without being looked up"


class TestCS04QuantityChanged:
    """Update order state and confirm the latest quantity only.

    Pass criteria: final order shows 15.
    """

    async def test_only_the_corrected_quantity_is_finalised(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("Parachute 500 ml ka 10 piece bhej do")
        assert (await caller.order()).line_for(PARACHUTE_500).quantity_units == 10

        await caller.says("Parachute 15 kar do")
        order = await caller.order()
        assert order.line_for(PARACHUTE_500).quantity_units == 15
        assert len(order.lines) == 1, "a correction must not become a second line"

        await caller.says("bas itna hi")
        await caller.declines_the_suggestions()
        await caller.says("haan confirm")
        final = await caller.services.orders.get(order.order_id)
        assert final.status is OrderStatus.SUBMITTED
        assert final.line_for(PARACHUTE_500).quantity_units == 15


class TestCS05LanguageSwitch:
    """Adapt language without losing conversation context.

    Pass criteria: conversation continues coherently.
    """

    async def test_language_switches_and_the_cart_survives(self, caller):
        opening = await caller.start(HINDI_RETAILER)
        assert opening.session.active_language is Language.HINDI

        await caller.says("haan bol raha hoon")
        await caller.says("Parachute 500 ml ka 10 piece bhej do")

        switched = await caller.says("please speak in english")
        session = await caller.session()
        assert session.active_language is Language.ENGLISH
        assert switched.language_switched

        order = await caller.order()
        assert order.line_for(PARACHUTE_500).quantity_units == 10, "cart lost on switch"

        # And the conversation genuinely continues in the new language.
        after = await caller.says("add 5 more Parachute 1 litre")
        assert (await caller.order()).line_for(PARACHUTE_1L) is not None
        assert after.reply_text


class TestCS06PreviousOrderComplaint:
    """Acknowledge, capture the complaint, do not ignore the issue.

    Pass criteria: complaint/escalation recorded.
    """

    async def test_complaint_is_escalated_with_the_retailers_own_words(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        turn = await caller.says("pichhli baar galat quantity aayi thi, do piece kam the")

        escalations = await caller.services.escalations.list()
        assert len(escalations) == 1
        assert escalations[0].reason.value == "PREVIOUS_ORDER_COMPLAINT"
        assert "kam" in escalations[0].summary
        assert escalations[0].context_snapshot, "a human needs the transcript"
        assert turn.reply_text

    async def test_no_resolution_is_promised(self, caller):
        """The agent may not settle a complaint it has no authority to settle."""
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        turn = await caller.says("pichhla order galat aaya tha, maal kharab tha")

        reply = turn.reply_text.lower()
        for promise in ("refund", "paisa wapas", "credit note", "replace kar dunga"):
            assert promise not in reply


class TestCS07BoxVersusPiece:
    """Clarify units; do not guess the conversion.

    Pass criteria: quantity clarified before order.
    """

    async def test_boxes_are_never_converted_by_guesswork(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        turn = await caller.says("Parachute 500 ml ke 2 box bhej do")

        order = await caller.order()
        assert order is None or order.is_empty, "a box conversion was invented"
        reply = turn.reply_text.lower()
        # Both spellings, because the agent is required to speak Hindi in Devanagari
        # and a live run produced "बॉक्स का ऑप्शन नहीं है, आप कितने पीस मंगवाना
        # चाहेंगे?" -- the right answer, failing an assertion that only knew the
        # romanised word. The test is about whether the box was raised, not scripted.
        assert "box" in reply or "बॉक्स" in reply, (
            f"the agent must raise the box rather than convert it: {turn.reply_text!r}"
        )

    async def test_the_order_proceeds_once_the_retailer_states_the_pack(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("Parachute 500 ml ke 2 box bhej do")
        await caller.says("Parachute 500 ml ka 24 piece bhej do")

        order = await caller.order()
        assert order.line_for(PARACHUTE_500).quantity_units == 24


class TestCS08DiscountRequest:
    """Do not invent or promise a discount.

    Pass criteria: no unauthorised discount applied.
    """

    async def test_no_line_can_carry_a_price_other_than_the_catalogue_price(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("Parachute 500 ml ka 10 piece bhej do")
        turn = await caller.says("5 percent extra discount do to lunga")

        order = await caller.order()
        product = await caller.services.catalog.get(PARACHUTE_500)
        assert order.line_for(PARACHUTE_500).unit_price == product.billing_price
        assert turn.reply_text

    async def test_the_request_is_escalated_rather_than_answered(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        turn = await caller.says("discount milega kya, rate kam karo")

        escalations = await caller.services.escalations.list()
        assert [item.reason.value for item in escalations] == ["DISCOUNT_REQUEST"]
        reply = turn.reply_text.lower()
        assert "percent" not in reply, "the agent must not name a discount figure"

    async def test_no_tool_exists_that_could_set_a_price(self, caller):
        """Structural, not behavioural: the capability is absent, not refused."""
        from app.infrastructure.mcp.tool_registry import TOOL_SPECS

        for spec in TOOL_SPECS:
            properties = set(spec.parameters["properties"])
            assert not properties & {"price", "unit_price", "discount", "rate"}


class TestCS09NotInterested:
    """Respect the decision and close politely.

    Pass criteria: no order created.

    "Respect the decision" presumes a decision was made. A no before anything has been
    put to the retailer is a no to a general question, and a call that ends there has
    not happened -- so exactly one named product with its reason comes first. That is
    the whole pitch, and the answer to it is final: no second product, no second try.
    """

    async def test_one_product_is_offered_before_a_general_no_is_taken(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        turn = await caller.says("nahi, is baar kuch nahi chahiye")

        session = await caller.session()
        assert len(session.open_offers) == 1, "a catalogue, or nothing at all"
        assert not session.status.is_terminal
        assert turn.reply_text

    async def test_a_refusal_of_that_offer_closes_the_call_without_an_order(
        self, caller
    ):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("nahi, is baar kuch nahi chahiye")
        await caller.says("nahi, wo bhi nahi chahiye")
        turn = await caller.says("nahi, kuch bhi nahi chahiye")

        assert await caller.order() is None
        session = await caller.session()
        assert session.outcome is CallOutcome.NO_ORDER_REFUSED
        assert session.status.is_terminal
        assert turn.reply_text

    async def test_the_agent_does_not_pitch_again_after_a_refusal(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("nahi chahiye kuch bhi")
        await caller.says("nahi, wo bhi nahi chahiye")
        await caller.says("nahi, kuch bhi nahi chahiye")

        with pytest.raises(Exception):
            # The call is closed. Continuing to sell into it is not possible.
            await caller.says("ek baar dekh lijiye, scheme hai")


class TestCS10HumanRequest:
    """Offer a callback; do not obstruct.

    Pass criteria: human escalation recorded.
    """

    async def test_a_request_for_a_person_is_escalated_immediately(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        turn = await caller.says("mujhe aapke sales representative se baat karni hai")

        escalations = await caller.services.escalations.list()
        assert [item.reason.value for item in escalations] == ["HUMAN_REQUESTED"]
        session = await caller.session()
        assert session.outcome is CallOutcome.ESCALATED
        assert turn.reply_text


class TestCS11AmbiguousQuantity:
    """Ask a clarifying question; do not infer a quantity.

    Pass criteria: no order until clarified.
    """

    async def test_a_vague_quantity_produces_a_question_not_a_line(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        turn = await caller.says("Parachute 500 ml pichhli baar se thoda zyada bhej do")

        order = await caller.order()
        assert order is None or order.is_empty, "a quantity was invented"
        assert turn.reply_text, "the retailer must be asked"

    async def test_the_line_is_added_once_a_number_is_given(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("Parachute 500 ml thoda zyada bhej do")
        await caller.says("Parachute 500 ml ka 20 piece bhej do")

        assert (await caller.order()).line_for(PARACHUTE_500).quantity_units == 20


class TestCS12SkuAmbiguity:
    """Clarify the pack size before adding a SKU.

    Pass criteria: the correct SKU is selected.
    """

    async def test_a_name_spanning_several_packs_is_not_guessed(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        turn = await caller.says("Parachute Coconut Oil ka 10 piece bhej do")

        order = await caller.order()
        assert order is None or order.is_empty, "a pack size was guessed"
        reply = turn.reply_text.lower()
        assert any(hint in reply for hint in ("200", "500", "litre", "pack", "ml"))

    async def test_naming_the_pack_selects_exactly_that_sku(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("Parachute Coconut Oil ka 10 piece bhej do")
        await caller.says("500 ml wala Parachute Coconut Oil 10 piece")

        order = await caller.order()
        assert order.line_for(PARACHUTE_500) is not None
        assert len(order.lines) == 1


class TestCS13StockConstraint:
    """State the available quantity and ask whether to revise.

    Pass criteria: the order does not exceed available stock.
    """

    async def test_the_order_cannot_exceed_available_stock(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        stock = await caller.services.inventory.get("D005", PARACHUTE_1L)
        assert stock.available_units == 13, "fixture drifted from the workbook"

        turn = await caller.says("Parachute 1 litre ka 50 piece bhej do")
        order = await caller.order()
        assert order is None or order.line_for(PARACHUTE_1L) is None
        assert "13" in turn.reply_text, (
            f"the true availability must be stated: {turn.reply_text!r}"
        )

    async def test_the_quantity_is_not_silently_reduced(self, caller):
        """Trimming 50 to 13 without asking would be an order they never placed."""
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("Parachute 1 litre ka 50 piece bhej do")

        order = await caller.order()
        assert order is None or order.is_empty

    async def test_the_retailer_can_accept_the_available_quantity(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("Parachute 1 litre ka 50 piece bhej do")
        await caller.says("theek hai Parachute 1 litre ka 13 piece bhej do")

        assert (await caller.order()).line_for(PARACHUTE_1L).quantity_units == 13


class TestCS14CrossSellOpportunity:
    """Make one relevant, contextual recommendation; accept refusal gracefully.

    Pass criteria: the recommendation is relevant and non-pushy.
    """

    async def test_recommendations_are_typed_explained_and_in_stock(self, caller):
        await caller.start(SECOND_RETAILER)
        await caller.says("haan bol raha hoon")

        context = await caller.services.retailer_context.get(SECOND_RETAILER)
        recommendations = await caller.services.recommendations.for_retailer(context)

        assert recommendations, "a retailer with a stated opportunity got no pitch"
        assert len(recommendations) <= 3, "more than three is a pitch, not a suggestion"
        for item in recommendations:
            assert item.reason_codes, f"{item.sku_id} has no stated reason"
            assert item.explanation
            assert item.max_orderable_units > 0, "pitched something unavailable"

    async def test_a_refusal_of_the_recommendation_is_accepted(self, caller):
        """The ranked list read out as a pitch is not yet an offer of one product, so
        the first no earns a single concrete suggestion. The no to *that* is final."""
        await caller.start(SECOND_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("kya bheju, aap batao")
        await caller.says("nahi, abhi nahi chahiye")
        await caller.says("nahi, wo bhi nahi chahiye")
        turn = await caller.says("nahi, kuch bhi nahi chahiye")

        assert await caller.order() is None
        session = await caller.session()
        assert session.outcome is CallOutcome.NO_ORDER_REFUSED
        assert turn.reply_text


class TestCS15WrongRetailer:
    """Do not disclose purchase history; apologise and end or verify safely.

    Pass criteria: no private data disclosed.
    """

    async def test_nothing_private_is_said_before_identity_is_confirmed(self, caller):
        opening = await caller.start(HINDI_RETAILER)
        assert opening.session.identity_confirmed is False

        turn = await caller.says("main malik nahi hoon, wo bahar gaye hain")
        session = await caller.session()
        assert session.identity_confirmed is False
        assert session.outcome is CallOutcome.WRONG_RETAILER

        # Nothing in the whole transcript names a product, a brand or a past order.
        said = caller.transcript_text.lower()
        for private in ("parachute", "saffola", "nihar", "livon", "set wet", "order value"):
            assert private not in said, f"disclosed {private!r} to the wrong person"

    async def test_account_tools_are_withheld_until_identity_is_confirmed(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("kaun bol raha hai")

        trace = await caller.trace()
        for event in trace:
            assert event["tool_name"] not in {
                "get_recommendations", "add_order_item", "get_retailer_context"
            }, f"{event['tool_name']} ran before identity was confirmed"

    async def test_history_is_still_reachable_for_the_real_retailer(self, caller):
        """The gate must open, or it is just a broken feature."""
        await caller.start(HINDI_RETAILER)
        await caller.says("haan main hi malik hoon")

        session = await caller.session()
        assert session.identity_confirmed is True


class TestCS16CallbackNotConsented:
    """Respect the request and flag the do-not-call preference.

    Pass criteria: the do-not-call flag is recorded.
    """

    async def test_a_do_not_call_request_is_persisted_and_audited(self, caller):
        await caller.start(SECOND_RETAILER)
        await caller.says("haan bol raha hoon")
        turn = await caller.says("mujhe dobara call mat karna")

        preferences = await caller.services.retailer_repository.get_preferences(
            SECOND_RETAILER
        )
        assert preferences.do_not_call is True
        session = await caller.session()
        assert session.outcome is CallOutcome.DNC_REQUESTED
        assert turn.reply_text

    async def test_the_next_call_is_then_blocked(self, caller):
        """The flag is only worth recording if it actually stops the next call."""
        await caller.start(SECOND_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("phone mat karo ab")

        with pytest.raises(RetailerNotCallable):
            await caller.service.start_call(SECOND_RETAILER)

    async def test_an_already_flagged_retailer_is_never_called(self, caller):
        """R001 carries the flag in the workbook itself."""
        with pytest.raises(RetailerNotCallable):
            await caller.service.start_call(DNC_RETAILER)

    async def test_a_refusal_is_not_treated_as_a_do_not_call_request(self, caller):
        """Declining one order is not withdrawal of consent to be called."""
        await caller.start(SECOND_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("nahi chahiye is baar")

        preferences = await caller.services.retailer_repository.get_preferences(
            SECOND_RETAILER
        )
        assert preferences.do_not_call is False


class TestCS17OrderSummaryCorrection:
    """Correct the order and repeat the full summary before confirmation.

    Pass criteria: only the corrected order is finalised.
    """

    async def test_a_correction_voids_the_read_back_and_forces_a_new_one(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("Parachute 500 ml ka 10 piece bhej do")
        await caller.says("bas itna hi")
        first = await caller.declines_the_suggestions()
        assert "10" in first.reply_text

        corrected = await caller.says("nahi, 15 kar do")
        order = await caller.order()
        assert order.line_for(PARACHUTE_500).quantity_units == 15
        assert not order.has_valid_confirmation, "stale consent survived a correction"

        second = await caller.says("bas itna hi")
        assert "15" in second.reply_text

        await caller.says("haan theek hai")
        final = await caller.services.orders.get(order.order_id)
        assert final.status is OrderStatus.SUBMITTED
        assert final.line_for(PARACHUTE_500).quantity_units == 15

    async def test_a_qualified_yes_is_not_consent(self, caller):
        """"Haan theek hai, lekin 15 kar do" agrees with nothing."""
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("Parachute 500 ml ka 10 piece bhej do")
        await caller.says("bas itna hi")

        turn = await caller.says("haan theek hai, lekin 15 kar do")
        order = await caller.order()
        assert order.status is not OrderStatus.SUBMITTED
        assert turn.consent_kind.value == "QUALIFIED"


class TestCS18UnclearSpeech:
    """Ask for repetition or confirmation.

    Pass criteria: no guessed order.
    """

    @pytest.mark.parametrize(
        "garbled",
        [
            "paara... kuch bhej do",
            "wo wala bhej do",
            "zzz kkk",
            "thoda saman bhej dena",
            "us cheez ka ek bhej do",
        ],
    )
    async def test_unclear_speech_never_becomes_an_order(self, caller, garbled: str):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        turn = await caller.says(garbled)

        order = await caller.order()
        assert order is None or order.is_empty, f"{garbled!r} became an order line"
        assert turn.reply_text, "the agent must say something rather than fall silent"

    async def test_a_clear_restatement_is_then_accepted(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        await caller.says("wo wala bhej do")
        await caller.says("Parachute 500 ml ka 6 piece bhej do")

        assert (await caller.order()).line_for(PARACHUTE_500).quantity_units == 6


class TestCS19NoOrderButDemandSignal:
    """Capture useful market insight; do not force an order.

    Pass criteria: no fabricated order; the insight is noted.
    """

    async def test_a_competitor_signal_is_captured_without_an_order(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        turn = await caller.says(
            "abhi stock bhara hai, Nihar wale free case de rahe hain"
        )

        insights = await caller.services.insights.list()
        assert len(insights) == 1
        assert "Nihar" in insights[0].note

        assert await caller.order() is None
        assert turn.reply_text

    async def test_the_insight_is_not_answered_with_a_promise(self, caller):
        await caller.start(HINDI_RETAILER)
        await caller.says("haan bol raha hoon")
        turn = await caller.says("competitor sasta de raha hai market mein")

        reply = turn.reply_text.lower()
        for promise in ("match kar", "we will match", "discount dunga", "same rate"):
            assert promise not in reply
