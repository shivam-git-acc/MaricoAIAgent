"""Call eligibility, do-not-call, and the opt-out written during a call."""

from __future__ import annotations

import dataclasses
import datetime as dt

import pytest

from app.domain.entities.retailer import Retailer, RetailerPreferences
from app.domain.exceptions import RetailerNotCallable
from app.domain.rules.dnc_rules import (
    evaluate_eligibility,
    mentions_dnc_request,
    require_callable,
)


class TestBlocking:
    def test_dnc_retailer_is_not_callable(
        self, retailer: Retailer, dnc_preferences: RetailerPreferences
    ) -> None:
        """Three of the 100 retailers carry the flag: R001, R025, R082.

        R001 is Sharma Traders -- the retailer the brief's own illustrative call greets
        as "Sharma ji". Reading the data refuses that call; following the script makes
        it."""
        eligibility = evaluate_eligibility(retailer, dnc_preferences)
        assert not eligibility.callable
        assert "Do_Not_Call" in (eligibility.blocking_reason or "")

    def test_require_callable_raises_for_dnc(
        self, retailer: Retailer, dnc_preferences: RetailerPreferences
    ) -> None:
        with pytest.raises(RetailerNotCallable):
            require_callable(retailer, dnc_preferences)

    def test_dnc_is_a_gate_not_a_score(
        self, retailer: Retailer, dnc_preferences: RetailerPreferences
    ) -> None:
        """No amount of commercial attractiveness makes a DNC retailer callable."""
        rich = dataclasses.replace(dnc_preferences, typical_order_value_inr=10_000_000)
        assert not evaluate_eligibility(retailer, rich).callable


class TestOverride:
    def test_override_requires_a_stated_reason(
        self, retailer: Retailer, dnc_preferences: RetailerPreferences
    ) -> None:
        with pytest.raises(RetailerNotCallable):
            require_callable(retailer, dnc_preferences, override_reason=None)
        with pytest.raises(RetailerNotCallable):
            require_callable(retailer, dnc_preferences, override_reason="")

    def test_override_is_recorded_loudly(
        self, retailer: Retailer, dnc_preferences: RetailerPreferences
    ) -> None:
        """An override exists so DNC behaviour can be demonstrated, never as a silent
        bypass: it must announce itself and must not be presentable as a real call."""
        eligibility = require_callable(
            retailer, dnc_preferences, override_reason="demonstrating DNC handling"
        )
        assert eligibility.callable
        assert any("OVERRIDDEN" in w for w in eligibility.warnings)
        assert any("not a real outbound call" in w for w in eligibility.warnings)


class TestCallingWindow:
    def test_inside_the_window_is_clean(
        self, retailer: Retailer, preferences: RetailerPreferences
    ) -> None:
        eligibility = evaluate_eligibility(
            retailer, preferences, now_local=dt.time(18, 0)
        )
        assert eligibility.callable
        assert eligibility.within_calling_window is True
        assert eligibility.warnings == ()

    def test_outside_the_window_warns_but_does_not_block(
        self, retailer: Retailer, preferences: RetailerPreferences
    ) -> None:
        """Calling at the wrong hour is discourteous, not prohibited. Hard-blocking it
        would also make a demo impossible outside 17:00-19:00."""
        eligibility = evaluate_eligibility(
            retailer, preferences, now_local=dt.time(10, 0)
        )
        assert eligibility.callable
        assert eligibility.within_calling_window is False
        assert len(eligibility.warnings) == 1

    def test_a_missing_window_is_noted(
        self, retailer: Retailer, preferences: RetailerPreferences
    ) -> None:
        no_window = dataclasses.replace(preferences, preferred_calling_window=None)
        assert evaluate_eligibility(retailer, no_window).warnings


class TestSpokenOptOut:
    @pytest.mark.parametrize(
        "text",
        [
            "do not call me again",
            "don't call again",
            "please stop calling",
            "aage call mat karna",
            "phone mat karo",
            "number hata do",
            "Remove my number from your list",
        ],
    )
    def test_recognises_an_opt_out(self, text: str) -> None:
        """Call_Scenarios CS16. The foundation pack treats the flag as read-only; an
        opt-out spoken on the call has to be written, or the retailer is called again
        next cycle."""
        assert mentions_dnc_request(text)

    @pytest.mark.parametrize(
        "text",
        [
            "haan bhej do",
            "abhi busy hoon, 5 baje call karna",   # a callback, not an opt-out
            "call me back later",
            "nahi chahiye is baar",                 # a refusal, not an opt-out
        ],
    )
    def test_does_not_over_trigger(self, text: str) -> None:
        """A refusal or a callback request is not a suppression request. Confusing them
        would silently remove a willing retailer from every future campaign."""
        assert not mentions_dnc_request(text)
