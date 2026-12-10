"""Quantity understanding, including the colloquial cases the brief calls for.

The guiding principle under test is restraint: a parser that maps vague speech to a
plausible number has invented an order. Every ``AMBIGUOUS`` assertion below is a case
where guessing would be worse than asking.
"""

from __future__ import annotations

import pytest

from app.domain.rules.quantity_parser import (
    HistoryAnchor,
    QuantityParseKind,
    parse_quantity,
    states_this_measure,
)

K = QuantityParseKind


class TestExactQuantities:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("15", 15),
            ("15 pieces", 15),
            ("500 ml ke 15 pieces", 15),          # pack figure must not win
            ("500 ml ke 15 aur 200 ml ke 10 de dijiye", 10),
            ("१५ pieces", 15),           # Devanagari digits
            ("paanch", 5),
            ("panch pieces", 5),
            ("pandrah", 15),
            ("bees", 20),
            ("pachchis pieces", 25),
            ("ek sau", 100),
            ("do boxes", 2),                       # count parsed; unit refused later
            ("10 litre", 10),
        ],
    )
    def test_exact(self, text: str, expected: int) -> None:
        parsed = parse_quantity(text)
        assert parsed.kind is K.EXACT
        assert parsed.count == expected

    @pytest.mark.parametrize(
        ("text", "expected"),
        [("ek dozen", 12), ("do darjan", 24), ("aadha dozen", 6), ("half a dozen", 6)],
    )
    def test_grouping_words(self, text: str, expected: int) -> None:
        parsed = parse_quantity(text)
        assert parsed.kind is K.EXACT
        assert parsed.count == expected


class TestHindiVerbParticles:
    """"bhej do" is "please send", not "send two".

    Hindi imperatives end in a particle spelled exactly like a numeral. Reading it as a
    number turns a vague request into a confident two-unit order, which is the worst
    available failure: it is silent, and it produces a real order line.
    """

    @pytest.mark.parametrize(
        "text",
        ["thoda zyada bhej do", "kuch bhej do", "thoda bhej do", "kuch de do"],
    )
    def test_particle_is_not_the_number_two(self, text: str) -> None:
        parsed = parse_quantity(text)
        assert parsed.kind is K.AMBIGUOUS, f"{text!r} must not yield a number"
        assert parsed.count is None

    @pytest.mark.parametrize(
        ("text", "expected"),
        [("do pieces bhej do", 2), ("do boxes", 2), ("ek dozen bhej do", 12)],
    )
    def test_genuine_numerals_still_parse(self, text: str, expected: int) -> None:
        assert parse_quantity(text).count == expected

    def test_english_no_is_not_nine(self) -> None:
        assert parse_quantity("no").count is None

    def test_english_so_is_not_hundred(self) -> None:
        assert parse_quantity("so").count is None


class TestHistoryAnchors:
    @pytest.mark.parametrize(
        ("text", "anchor"),
        [
            ("same as last time", HistoryAnchor.SAME_AS_LAST),
            ("pichhli baar jitna", HistoryAnchor.SAME_AS_LAST),
            ("double of last time", HistoryAnchor.DOUBLE_LAST),
            ("monthly average bhej do", HistoryAnchor.MONTHLY_AVERAGE),
        ],
    )
    def test_resolvable_from_purchase_history(
        self, text: str, anchor: HistoryAnchor
    ) -> None:
        parsed = parse_quantity(text)
        assert parsed.kind is K.HISTORY_REFERENCE
        assert parsed.history_anchor is anchor


class TestAmbiguity:
    @pytest.mark.parametrize(
        "text",
        [
            "send a few more than last time",   # Call_Scenarios CS11 verbatim
            "pichhli baar se zyada",
            "thoda",
            "some pieces",
            "a few pieces",
        ],
    )
    def test_vague_requests_force_a_question(self, text: str) -> None:
        parsed = parse_quantity(text)
        assert parsed.kind is K.AMBIGUOUS
        assert parsed.count is None
        assert parsed.clarification

    def test_direction_without_magnitude_is_not_resolvable_from_history(self) -> None:
        """"A few more than last time" names a direction, not an amount. Purchase
        history cannot supply the missing magnitude, so this must still ask."""
        parsed = parse_quantity("send a few more than last time")
        assert parsed.kind is K.AMBIGUOUS
        assert parsed.history_anchor is HistoryAnchor.MORE_THAN_LAST

    def test_fractional_count_asks_rather_than_rounds(self) -> None:
        parsed = parse_quantity("2.5 pieces")
        assert parsed.kind is K.AMBIGUOUS
        assert "whole units" in (parsed.clarification or "")

    def test_zero_is_treated_as_a_question(self) -> None:
        assert parse_quantity("0 pieces").kind is K.AMBIGUOUS


class TestNotAQuantityAtAll:
    @pytest.mark.parametrize(
        "text",
        [
            "Parachute ka stock thoda kam hai",   # the brief's own opening line
            "Parachute ka stock kam hai",
            "Haan bataiye",
            "",
        ],
    )
    def test_remarks_do_not_become_quantity_questions(self, text: str) -> None:
        """A vague adjective describing their shelf is not a request for an unspecified
        amount. Answering "stock thoda kam hai" with "how many units exactly?" is a
        non-sequitur -- and it is the first thing the retailer says in the brief."""
        assert parse_quantity(text).kind is K.NONE


class TestQuantityAnchoredOnHistory:
    """A pack size stated alongside an anchor is a pack size, not a count.

    These four cases sit next to each other and have to come out differently, which is
    the whole difficulty: the same digit-plus-measurement pattern means a quantity in
    one sentence and a pack in the next, and which it is depends on what else is in the
    sentence.
    """

    def test_an_anchor_with_a_pack_size_yields_no_count(self) -> None:
        parse = parse_quantity("Livon Serum 50 ml same as last time")
        assert parse.kind is QuantityParseKind.HISTORY_REFERENCE
        assert parse.count is None, "the 50 is the pack, not thirty-three bottles"
        assert parse.history_anchor is HistoryAnchor.SAME_AS_LAST

    def test_a_measured_quantity_with_no_anchor_is_still_a_quantity(self) -> None:
        parse = parse_quantity("10 litre Saffola Gold bhej do")
        assert parse.kind is QuantityParseKind.EXACT
        assert parse.count == 10

    def test_an_explicit_count_beats_an_anchor_word(self) -> None:
        """"Pichhli baar ke jitna" with a number attached means the number."""
        parse = parse_quantity("Parachute 500 ml ka 12 piece bhej do")
        assert parse.kind is QuantityParseKind.EXACT
        assert parse.count == 12

    def test_doubling_is_recognised_as_an_anchor_not_a_multiplier(self) -> None:
        parse = parse_quantity("Saffola Masala Oats double bhej do")
        assert parse.history_anchor is HistoryAnchor.DOUBLE_LAST
        assert parse.count is None

    def test_a_direction_without_a_magnitude_is_ambiguous(self) -> None:
        parse = parse_quantity("thoda zyada pichhli baar se bhej do")
        assert parse.kind is QuantityParseKind.AMBIGUOUS
        assert parse.clarification


class TestWhetherTheMeasureWasTheirs:
    """``states_this_measure`` separates a figure the retailer gave from one an agent
    supplied, in the one case ``stated_counts`` deliberately cannot answer.

    ``stated_counts`` skips a numeral that is followed by a measurement unit, because
    "Parachute 200 ml bhej do" names a pack rather than ordering two hundred bottles.
    That is right for a pack size and wrong for "Saffola Gold 10 litre", where the ten
    is the retailer's own amount and the workbook's rule converts it into ten packs.
    Asking "is there any number in the sentence" cannot tell the two apart -- both have
    one. Asking whether the *pair* the agent reported, number and unit together, is the
    pair that was spoken can.
    """

    def test_a_measure_they_spoke_is_theirs(self) -> None:
        assert states_this_measure("Saffola Gold 10 litre bhej do", 10, "litre")

    def test_the_same_measure_in_their_own_words(self) -> None:
        assert states_this_measure("Saffola Gold do litre bhej do", 2, "litre")

    def test_a_weight_counts_the_same_way(self) -> None:
        assert states_this_measure("Saffola Oats 2 kg chahiye", 2, "kg")

    def test_a_pack_size_is_not_an_amount_they_gave(self) -> None:
        """The exact bug this exists to keep caught: the five hundred names the pack,
        and the one piece came from the model."""
        assert not states_this_measure("Parachute 500 ml bhej dijiye", 1, "piece")

    def test_a_measurement_unit_is_not_a_way_around_the_question(self) -> None:
        """One litre is as invented as one piece was when nobody said either."""
        assert not states_this_measure("Parachute 500 ml bhej dijiye", 1, "ml")

    def test_a_pack_size_read_back_as_itself_is_theirs(self) -> None:
        """Harmless, and true: five hundred millilitres is one 500 ml pack either way,
        and the unit resolver reaches the same line."""
        assert states_this_measure("Parachute 500 ml bhej dijiye", 500, "ml")

    def test_a_selling_unit_never_qualifies(self) -> None:
        """Pieces, sachets and packs count rather than measure, so there is nothing for
        the resolver to convert and no reason to stand the guard aside."""
        assert not states_this_measure("Oats ke 12 sachet bhej do", 12, "sachet")

    def test_a_different_number_in_the_same_unit_is_not_theirs(self) -> None:
        assert not states_this_measure("Saffola Gold 10 litre bhej do", 5, "litre")

    def test_no_unit_at_all(self) -> None:
        assert not states_this_measure("Saffola Gold 10 litre bhej do", 10, None)

    def test_an_empty_utterance(self) -> None:
        assert not states_this_measure("", 10, "litre")
