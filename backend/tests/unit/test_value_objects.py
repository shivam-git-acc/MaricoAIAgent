"""Money, pack size, quantity and the confirmation snapshot hash."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.domain.value_objects import Money, PackSize, Quantity, SkuId, SnapshotHash
from app.domain.value_objects.pack_size import Dimension, UNDEFINED_BULK_UNITS


class TestMoney:
    def test_integer_paise_avoids_float_drift(self) -> None:
        assert Money.from_rupees("0.1") + Money.from_rupees("0.2") == Money.from_rupees("0.3")

    def test_challenge_illustrative_order_total(self) -> None:
        """15 x 176 + 10 x 84 + 10 x 168 = 5,160 -- the brief's own example order."""
        total = (
            Money.from_rupees(176) * 15
            + Money.from_rupees(84) * 10
            + Money.from_rupees(168) * 10
        )
        assert total == Money.from_rupees(5160)
        assert total.to_display() == "Rs 5,160"

    def test_rejects_float_paise(self) -> None:
        with pytest.raises(TypeError):
            Money(176.5)  # type: ignore[arg-type]

    def test_cannot_multiply_by_fraction(self) -> None:
        with pytest.raises(TypeError):
            Money.from_rupees(176) * 1.5  # type: ignore[operator]


class TestPackSize:
    @pytest.mark.parametrize(
        ("raw", "dimension", "base"),
        [
            ("500 ml", Dimension.VOLUME, 500),
            ("1 litre", Dimension.VOLUME, 1000),
            ("5 litre", Dimension.VOLUME, 5000),
            ("40 g", Dimension.MASS, 40),
            ("1 kg", Dimension.MASS, 1000),
            ("340 g", Dimension.MASS, 340),
        ],
    )
    def test_parses_every_shape_present_in_the_catalogue(
        self, raw: str, dimension: Dimension, base: int
    ) -> None:
        pack = PackSize.parse(raw)
        assert pack.dimension is dimension
        assert pack.base_quantity == base

    def test_unparseable_pack_is_count_and_not_measurable(self) -> None:
        pack = PackSize.parse("combo offer")
        assert pack.dimension is Dimension.COUNT
        assert not pack.is_measurable

    def test_exact_division_only(self) -> None:
        five_litre = PackSize.parse("5 litre")
        assert five_litre.packs_for_base_quantity(Decimal(10_000)) == 2
        # 7 litres is not a whole number of 5-litre packs: refuse rather than round.
        assert five_litre.packs_for_base_quantity(Decimal(7_000)) is None

    def test_box_is_not_a_known_unit(self) -> None:
        assert "box" in UNDEFINED_BULK_UNITS
        assert "carton" in UNDEFINED_BULK_UNITS
        assert "piece" not in UNDEFINED_BULK_UNITS


class TestQuantity:
    @pytest.mark.parametrize("bad", [0, -1, -100])
    def test_rejects_non_positive(self, bad: int) -> None:
        with pytest.raises(ValueError):
            Quantity(bad)

    @pytest.mark.parametrize("bad", [1.5, "10", True])
    def test_rejects_non_integer(self, bad: object) -> None:
        with pytest.raises(TypeError):
            Quantity(bad)  # type: ignore[arg-type]

    def test_rejects_absurd_quantity(self) -> None:
        with pytest.raises(ValueError):
            Quantity(10_000_001)


class TestSkuId:
    def test_accepts_catalogue_form(self) -> None:
        assert str(SkuId("P001")) == "P001"

    @pytest.mark.parametrize("bad", ["parachute", "P1", "p001", "", "P0001"])
    def test_rejects_anything_that_is_not_a_sku(self, bad: str) -> None:
        with pytest.raises(ValueError):
            SkuId(bad)


class TestSnapshotHash:
    LINES = [("P001", 15, 17_600), ("P002", 10, 8_400)]

    def _hash(self, lines: list[tuple[str, int, int]]) -> SnapshotHash:
        return SnapshotHash.compute(
            retailer_id="R043", distributor_id="D005", lines=lines
        )

    def test_is_order_insensitive(self) -> None:
        assert self._hash(self.LINES) == self._hash(list(reversed(self.LINES)))

    def test_quantity_change_changes_the_hash(self) -> None:
        changed = [("P001", 20, 17_600), ("P002", 10, 8_400)]
        assert self._hash(self.LINES) != self._hash(changed)

    def test_price_change_changes_the_hash(self) -> None:
        discounted = [("P001", 15, 15_000), ("P002", 10, 8_400)]
        assert self._hash(self.LINES) != self._hash(discounted)

    def test_removing_a_line_changes_the_hash(self) -> None:
        assert self._hash(self.LINES) != self._hash(self.LINES[:1])

    def test_rejects_malformed_value(self) -> None:
        with pytest.raises(ValueError):
            SnapshotHash("not-a-hash")
