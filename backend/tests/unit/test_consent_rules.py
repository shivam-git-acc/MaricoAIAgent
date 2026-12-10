"""Consent detection, which is what makes the confirmation gate more than a prompt.

The asymmetry asserted throughout: hearing agreement that was not given places an
order the retailer never asked for, while missing agreement that was given costs one
repeated question. So every ambiguous case must resolve away from consent.
"""

from __future__ import annotations

import pytest

from app.domain.rules.consent_rules import (
    ConsentKind,
    detect_consent,
    mentions_amendment,
)


class TestPlainAgreement:
    @pytest.mark.parametrize(
        "utterance",
        [
            "yes", "yeah", "ok", "okay", "sure", "correct", "confirm", "done",
            "yes please", "go ahead", "please do", "that works", "sounds good",
            "haan", "haan ji", "ji haan", "theek hai", "thik hai", "bilkul",
            "sahi hai", "pakka", "chalega", "bhej do", "order kar do",
            "haan theek hai bhej do", "theek hai confirm kar do",
        ],
    )
    def test_agreement_is_consent(self, utterance: str) -> None:
        assert detect_consent(utterance).kind is ConsentKind.AFFIRMED
        assert detect_consent(utterance).is_consent

    @pytest.mark.parametrize(
        ("utterance", "language"),
        [
            ("hoy barobar", "Marathi"),
            ("ho", "Marathi"),
            ("hyan thik ache", "Bengali"),
            ("aama seri", "Tamil"),
            ("seri", "Tamil"),
            ("avunu sare", "Telugu"),
            ("howdu sari", "Kannada"),
            ("athe sheri", "Malayalam"),
            ("hoiba thik achi", "Odia"),
            ("હા બરાબર", "Gujarati"),
            ("हाँ ठीक है", "Hindi (Devanagari)"),
            ("ஆம் சரி", "Tamil (script)"),
        ],
    )
    def test_agreement_in_each_preferred_language(
        self, utterance: str, language: str
    ) -> None:
        signal = detect_consent(utterance)
        assert signal.is_consent, f"{language}: {utterance!r} read as {signal.kind}"


class TestRefusal:
    @pytest.mark.parametrize(
        "utterance",
        [
            "no", "nope", "no thanks", "not now", "not today", "not interested",
            "cancel it", "leave it", "never mind",
            "nahi", "nahin", "nahi chahiye", "abhi nahi", "rehne do",
            "zarurat nahi", "mat bhejo", "नहीं", "अभी नहीं",
            "nako", "illai", "vendaam", "ledu", "vaddu", "beda", "venda",
        ],
    )
    def test_refusal_is_not_consent(self, utterance: str) -> None:
        signal = detect_consent(utterance)
        assert signal.kind is ConsentKind.REFUSED
        assert not signal.is_consent

    def test_refusal_wins_when_both_are_present(self) -> None:
        """"Haan nahi chahiye" is a refusal.

        Reading the opening "haan" as agreement would place an order against an
        explicit no, so a refusal anywhere in the utterance settles it.
        """
        signal = detect_consent("haan nahi chahiye")
        assert signal.kind is ConsentKind.REFUSED
        assert signal.note is not None


class TestQualifiedAgreementIsNotConsent:
    """The commercially dangerous case: a yes with something attached."""

    @pytest.mark.parametrize(
        "utterance",
        [
            "haan lekin 10 kar do",
            "haan theek hai, lekin Parachute 10 kar do",
            "yes but only 5",
            "ok but make it 15",
            "yes, actually change the Saffola to 1 litre",
            "theek hai magar sirf do",
            "haan aur ek cheez add kar do",
            "ok wait, remove the oats",
            "haan thoda kam kar do",
            "yes instead give me the 500 ml",
        ],
    )
    def test_agreement_with_a_change_is_qualified(self, utterance: str) -> None:
        signal = detect_consent(utterance)
        assert signal.kind is ConsentKind.QUALIFIED
        assert not signal.is_consent
        assert signal.change_cues

    @pytest.mark.parametrize(
        "utterance", ["haan 15 kar do", "ok 20", "theek hai 8 bhej do", "yes 30 units"]
    )
    def test_agreement_carrying_a_number_is_qualified(self, utterance: str) -> None:
        """A quantity on a confirmation turn is an amendment, not agreement.

        The retailer who says "haan 15 kar do" to a read-back of 12 is asking for 15.
        Submitting the 12 would be placing an order they just corrected.
        """
        assert detect_consent(utterance).kind is ConsentKind.QUALIFIED

    @pytest.mark.parametrize(
        "utterance",
        ["haan kitna total hua", "ok what is the rate", "theek hai discount milega"],
    )
    def test_agreement_with_a_question_is_qualified(self, utterance: str) -> None:
        assert detect_consent(utterance).kind is ConsentKind.QUALIFIED


class TestNeitherAgreementNorRefusal:
    @pytest.mark.parametrize(
        "utterance",
        [
            "", "   ", "mujhe sochna padega", "stock kitna hai", "kitna total hua?",
            "abhi busy hoon", "kaun bol raha hai", "Parachute ka rate kya hai",
        ],
    )
    def test_no_signal_is_not_consent(self, utterance: str) -> None:
        signal = detect_consent(utterance)
        assert signal.kind in {ConsentKind.NONE, ConsentKind.REFUSED}
        assert not signal.is_consent


class TestFalsePositiveGuards:
    def test_ok_does_not_fire_inside_another_word(self) -> None:
        """Substring matching here would be a disaster: "stock" contains "ok"."""
        assert detect_consent("stock check karna hai").kind is ConsentKind.NONE

    def test_bare_honorific_ji_is_not_agreement(self) -> None:
        """In Hindi a bare "ji" is an honorific at least as often as a yes."""
        assert detect_consent("Sharma ji bol raha hoon").kind is ConsentKind.NONE

    def test_tag_question_na_is_not_a_refusal(self) -> None:
        """"Theek hai na" is agreement; "na" there is a tag particle, not Bengali no."""
        assert detect_consent("theek hai na").is_consent

    def test_haan_does_not_fire_inside_a_longer_token(self) -> None:
        assert detect_consent("Chauhan Traders").kind is ConsentKind.NONE


class TestAmendmentDetection:
    @pytest.mark.parametrize(
        "utterance",
        ["make it 15", "thoda kam kar do", "remove the oats", "20", "badal do"],
    )
    def test_amendments_are_detected(self, utterance: str) -> None:
        assert mentions_amendment(utterance)

    @pytest.mark.parametrize("utterance", ["haan", "yes", "theek hai", ""])
    def test_plain_agreement_is_not_an_amendment(self, utterance: str) -> None:
        assert not mentions_amendment(utterance)


class TestAcknowledgementIsNotAgreement:
    """The most expensive bug found in live use.

    A real call placed a Rs 936 order on "recommend kijiye acha kuch" -- *recommend
    something good*. The reader saw "acha" and submitted. In Hindi "accha" is a
    discourse marker ("I see", "right") at least as often as it is a yes, and it is
    also the ordinary adjective for "good", so a word that appears mid-sentence as an
    adjective was being read as consent to a read-back.

    These now fall short of the gate rather than through it. QUALIFIED costs one more
    turn in a genuinely ambiguous case; AFFIRMED costs a real order nobody agreed to.
    """

    @pytest.mark.parametrize(
        "utterance",
        [
            "recommend kijiye acha kuch",      # the live failure, verbatim
            "acha kuch recommend kijiye",
            "acha batao",
            "kuch acha dikhao",
            "accha",
            "acha",
            "good",
            "right",
        ],
    )
    def test_a_bare_acknowledgement_does_not_place_an_order(
        self, utterance: str
    ) -> None:
        signal = detect_consent(utterance)
        assert signal.kind is ConsentKind.QUALIFIED
        assert signal.kind is not ConsentKind.AFFIRMED

    @pytest.mark.parametrize(
        "utterance",
        [
            # The acknowledgement is there, but so is a real yes. The strong word
            # decides and nothing changes.
            "accha theek hai",
            "acha haan bhej do",
            "accha, bilkul kar dijiye",
            # Not acknowledgements at all.
            "haan confirm kar dijiye",
            "sounds good",
            "all good",
            "bilkul",
        ],
    )
    def test_a_real_yes_still_confirms(self, utterance: str) -> None:
        assert detect_consent(utterance).kind is ConsentKind.AFFIRMED
