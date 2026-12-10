"""Product catalogue entity (a row of Product_Master)."""

from __future__ import annotations

from dataclasses import dataclass

from app.domain.value_objects import Money, PackSize


@dataclass(frozen=True, slots=True)
class Product:
    sku_id: str
    brand: str
    product_name: str
    pack_size_raw: str
    category: str
    mrp: Money
    billing_price: Money
    selling_unit: str
    moq_units: int

    @property
    def pack(self) -> PackSize:
        return PackSize.parse(self.pack_size_raw)

    @property
    def display_name(self) -> str:
        """Always name + pack. Never the bare name: five names span several packs."""
        return f"{self.product_name} {self.pack_size_raw}"

    @property
    def price_for_order(self) -> Money:
        """Distributor billing price -- the retailer's buying price.

        MRP is reference information only. Using MRP for order value would overstate
        every total by 20-25% on this catalogue.
        """
        return self.billing_price

    def unit_label(self, quantity: int) -> str:
        unit = self.selling_unit
        if quantity == 1:
            return unit
        if unit == "piece":
            return "pieces"
        if unit == "sachet":
            return "sachets"
        return f"{unit}s"
