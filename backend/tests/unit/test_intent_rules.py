"""Intent reading, which is what lets all nineteen scenarios run without an LLM.

Each case here is phrased the way the Call_Scenarios sheet and ordinary Hindi/English
telecalling phrase it. The false-positive class is given its own section because that
is where keyword matching actually fails: an ordering verb inside a refusal, a greeting
word inside a sentence, a competitor's scheme read as a demand for one.
"""

from __future__ import annotations

import pytest

from app.domain.rules.intent_rules import (
    Intent,
    asks_to_end_call,
    denies_being_the_retailer,
    detect_intents,
    proposes_a_product,
    states_sufficient_stock,
)


def primary(text: str) -> Intent:
    return detect_intents(text).primary


class TestPrimaryIntent:
    @pytest.mark.parametrize(
        ("utterance", "expected"),
        [
            # ordering
            ("Parachute 500ml ka 12 piece bhej do", Intent.ORDER_REQUEST),
            ("10 litre Saffola Gold chahiye", Intent.ORDER_REQUEST),
            ("do dozen Livon serum bhejo", Intent.ORDER_REQUEST),
            ("add 5 packets of oats", Intent.ORDER_REQUEST),
            # deferral
            ("abhi main busy hoon, shaam 5 baje call karo", Intent.CALLBACK_REQUEST),
            ("customer aaye hain, baad mein baat karein", Intent.CALLBACK_REQUEST),
            ("kal subah call karna", Intent.CALLBACK_REQUEST),
            # identity
            ("malik nahi hai, galat number lagaya", Intent.IDENTITY_DENY),
            ("owner bahar gaye hain", Intent.IDENTITY_DENY),
            ("wrong number hai ye", Intent.IDENTITY_DENY),
            # complaint
            ("pichhli baar galat maal aaya tha", Intent.COMPLAINT),
            ("last delivery mein short supply thi", Intent.COMPLAINT),
            ("ek box leaking tha", Intent.COMPLAINT),
            # commercial
            ("discount milega kya, 5 percent kam karo", Intent.DISCOUNT_REQUEST),
            ("extra margin do to lenge", Intent.DISCOUNT_REQUEST),
            ("mujhe aadmi se baat karni hai", Intent.HUMAN_REQUEST),
            ("sales officer se baat karao", Intent.HUMAN_REQUEST),
            # do-not-call
            ("dobara call mat karo", Intent.DNC_REQUEST),
            ("mera number hata do list se", Intent.DNC_REQUEST),
            ("stop calling me", Intent.DNC_REQUEST),
            # queries
            ("Saffola ka stock hai kya", Intent.STOCK_QUERY),
            ("Parachute ka rate kya hai", Intent.PRICE_QUERY),
            ("kya bheju aap hi batao", Intent.RECOMMENDATION_REQUEST),
            # order lifecycle
            ("haan theek hai confirm kar do", Intent.CONFIRM_ORDER),
            ("bas itna hi", Intent.CONFIRM_ORDER),
            ("make it 15", Intent.AMENDMENT),
            ("oats hata do", Intent.REMOVE_ITEM),
            # other
            ("english mein baat karo please", Intent.LANGUAGE_SWITCH),
            ("Nihar wale free case de rahe hain", Intent.MARKET_INFO),
            ("nahi chahiye kuch bhi", Intent.REFUSAL),
        ],
    )
    def test_primary_intent(self, utterance: str, expected: Intent) -> None:
        assert primary(utterance) is expected


class TestUrgencyOrdering:
    def test_complaint_outranks_a_sale(self) -> None:
        """A retailer raising a problem gets that handled before anything is sold."""
        reading = detect_intents(
            "pichhli baar galat maal aaya tha, aur 10 piece bhej do"
        )
        assert reading.primary is Intent.COMPLAINT
        assert reading.has(Intent.ORDER_REQUEST)

    def test_do_not_call_outranks_everything_else(self) -> None:
        reading = detect_intents("stock hai kya? aur dobara call mat karna")
        assert reading.primary is Intent.DNC_REQUEST

    def test_identity_denial_outranks_a_do_not_call_reading(self) -> None:
        assert primary("galat number, malik nahi hai") is Intent.IDENTITY_DENY

    def test_complaint_and_callback_are_both_reported(self) -> None:
        reading = detect_intents(
            "pichhli baar bill galat tha, abhi busy hoon shaam ko call karo"
        )
        assert reading.primary is Intent.COMPLAINT
        assert reading.has(Intent.CALLBACK_REQUEST)


class TestFalsePositiveGuards:
    def test_refusal_is_not_an_order_despite_the_ordering_verb(self) -> None:
        """"Chahiye" means "want" and "nahi chahiye" means the opposite."""
        reading = detect_intents("nahi chahiye kuch bhi")
        assert reading.primary is Intent.REFUSAL
        assert not reading.has(Intent.ORDER_REQUEST)

    def test_a_refusal_with_a_counter_quantity_is_still_an_order(self) -> None:
        reading = detect_intents("20 nahi chahiye, 10 bhej do")
        assert reading.primary is Intent.ORDER_REQUEST

    def test_competitor_news_is_not_a_discount_demand(self) -> None:
        """Routing this to escalation would lose the insight and irritate them."""
        reading = detect_intents("Nihar wale free case de rahe hain")
        assert reading.primary is Intent.MARKET_INFO
        assert not reading.has(Intent.DISCOUNT_REQUEST)

    def test_an_actual_discount_demand_is_still_caught(self) -> None:
        assert primary("free case do to order karunga") is Intent.DISCOUNT_REQUEST

    def test_emphatic_hi_is_not_a_greeting(self) -> None:
        """The Hindi particle in "aap hi batao" is not the English "hi"."""
        assert not detect_intents("kya bheju aap hi batao").has(Intent.GREETING)

    def test_a_plain_order_is_not_an_amendment(self) -> None:
        """It reads as a qualified yes only because it carries a number."""
        reading = detect_intents("Parachute 500ml ka 12 piece bhej do")
        assert reading.primary is Intent.ORDER_REQUEST
        assert not reading.has(Intent.AMENDMENT)

    def test_callback_request_is_not_recorded_as_a_refusal(self) -> None:
        reading = detect_intents("abhi nahi, shaam ko call karo")
        assert reading.primary is Intent.CALLBACK_REQUEST
        assert not reading.has(Intent.REFUSAL)

    def test_do_not_call_is_not_recorded_as_a_refusal_to_buy(self) -> None:
        assert not detect_intents("ab phone mat karna").has(Intent.REFUSAL)

    def test_empty_input_is_unknown(self) -> None:
        assert primary("") is Intent.UNKNOWN
        assert primary("   ") is Intent.UNKNOWN


class TestLanguageRequest:
    @pytest.mark.parametrize(
        ("utterance", "expected"),
        [
            ("english mein baat karo", "English"),
            ("speak in english please", "English"),
            ("hindi mein boliye", "Hindi"),
            ("can you speak tamil", "Tamil"),
        ],
    )
    def test_requested_language_is_extracted(
        self, utterance: str, expected: str
    ) -> None:
        reading = detect_intents(utterance)
        assert reading.primary is Intent.LANGUAGE_SWITCH
        assert reading.requested_language == expected

    def test_no_language_is_reported_when_none_was_asked_for(self) -> None:
        assert detect_intents("10 piece bhej do").requested_language is None


class TestStatingTheyAlreadyHaveStock:
    """"Sab already stock hai" is an answer, and the only reply to it that does not
    insult the retailer is to accept it. The system knows when they last *bought*
    something from the distributor; only they can see what is still on the shelf. An
    agent that answers "but it has been twenty-two days, your stock must be low" is
    contradicting the one person on the call who is looking at it."""

    @pytest.mark.parametrize(
        "utterance",
        [
            "already in stock hai sab cheeze",
            "sab stock hai",
            "stock bhara hua hai",
            "maal pada hua hai bhai",
            "abhi stock full hai",
            "I have enough stock right now",
            "we are well stocked",
        ],
    )
    def test_a_statement_of_stock_is_recognised(self, utterance: str) -> None:
        assert states_sufficient_stock(utterance) is True

    @pytest.mark.parametrize(
        "utterance",
        [
            # A question about stock, which is the opposite request: they want a
            # lookup, not an acknowledgement.
            "Parachute ka stock hai kya",
            "stock kitna hai",
            # The negation. Read as a statement of stock this would retire the very
            # product they are telling you they need.
            "stock nahi hai",
            "maal khatam ho gaya",
            # Ordinary turns that happen to mention nothing of the kind.
            "10 piece bhej do",
            "abhi kuch nahi chahiye",
            "",
        ],
    )
    def test_everything_else_is_not(self, utterance: str) -> None:
        assert states_sufficient_stock(utterance) is False

    def test_a_question_is_still_a_question_when_it_contains_the_words(self) -> None:
        """"Stock hai?" and "stock hai." differ by one character and mean opposite
        things. The question mark is load-bearing."""
        assert states_sufficient_stock("sab stock hai?") is False
        assert states_sufficient_stock("sab stock hai") is True


class TestAskingToHangUp:
    """Read in code because the consequence of missing it is not a clumsy sentence,
    it is a session that reads ACTIVE after the retailer has gone."""

    @pytest.mark.parametrize(
        "utterance",
        [
            "rakh dijiye call",
            "call rakho",
            "phone rakhta hoon",
            "theek hai, rakhta hoon",
            "call band karo",
            "call cut karo",
            "hang up",
            "end the call",
            "disconnect the call please",
        ],
    )
    def test_it_is_recognised(self, utterance: str) -> None:
        assert asks_to_end_call(utterance) is True

    @pytest.mark.parametrize(
        "utterance",
        [
            # Asking to be called later is a callback, not a hang-up, and the two take
            # different endings.
            "shaam ko call karna",
            "kal call kar lena",
            # A do-not-call request is about every future call. Handled elsewhere.
            "dobara call mat karna",
            # Asking to keep being called is the opposite of hanging up, and shares
            # most of its letters with it.
            "call karte rahiye",
            # Ordinary turns.
            "nai chalega",
            "accha theek hai",
            "mujhe 5 piece bhej do",
            "",
        ],
    )
    def test_everything_else_is_not(self, utterance: str) -> None:
        assert asks_to_end_call(utterance) is False


class TestDenyingBeingTheRetailer:
    """Separated from "who is this?", which shares the IDENTITY_DENY intent with it.
    Both mean nothing about the account may be said; only one means there is nobody
    to say it to."""

    @pytest.mark.parametrize(
        "utterance",
        [
            "wrong number",
            "galat number lag gaya",
            "main malik nahi hoon",
            "wo bahar gaye hain",
            "malik nahi hai",
            "wrong shop",
        ],
    )
    def test_the_call_has_reached_the_wrong_person(self, utterance: str) -> None:
        assert denies_being_the_retailer(utterance) is True

    @pytest.mark.parametrize(
        "utterance",
        [
            # A question. It deserves an answer, not a hang-up.
            "kaun bol raha hai",
            "who is this",
            "who are you",
            # The opposite answer entirely.
            "haan main hi bol raha hoon",
            "mujhe 5 piece chahiye",
            "",
        ],
    )
    def test_everything_else_is_not(self, utterance: str) -> None:
        assert denies_being_the_retailer(utterance) is False


class TestOfferingSomethingVersusMentioningIt:
    """The sentence that decides what the retailer's next "nahi" means.

    "Parachute ka stock kaisa chal raha hai?" names a product and asks about it.
    "Parachute bhej dun?" puts it on the table. A no to the first is a deflection; a
    no to the second is a decision. Treating them alike ended a call in which nothing
    had been offered at all.
    """

    @pytest.mark.parametrize(
        "line",
        [
            "Saffola Oats bhej dun?",
            "Saffola Oats bhi daal dun, ya order final kar dun?",
            "Set Wet Hair Gel 250 g ke kitne piece bhejun?",
            "Saffola Honey 500 g dekh len?",
            "Ek baar bhijwa dun?",
            "Shall I add that too, or read the order back?",
            "How many units of Saffola Oats shall I send?",
            "क्या मैं Saffola Oats भेज दूँ?",
        ],
    )
    def test_a_proposal_is_recognised(self, line: str) -> None:
        assert proposes_a_product(line) is True

    @pytest.mark.parametrize(
        "line",
        [
            # The exact line from the call that closed too early.
            "Parachute Advansed Aloe Vera 200 ml ka stock kaisa chal raha hai, "
            "pichhli baar aapne 42 din pehle mangaya tha?",
            "नमस्ते जी! Parachute Advansed Aloe Vera 200 ml का स्टॉक कैसा चल रहा है?",
            "Saffola Oats aur Parachute ka stock kaisa chal raha hai?",
            "market kaisa chal raha hai",
            "Namaste, main Marico se bol raha hoon.",
            "",
        ],
    )
    def test_a_mention_is_not(self, line: str) -> None:
        assert proposes_a_product(line) is False
