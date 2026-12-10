"""Catalogue lookup and SKU resolution.

The hard part is not search, it is refusing to guess. A retailer says "Parachute" and
means one of six SKUs; says "Parachute small bottle" and means one of three 200 ml
variants. Resolution therefore returns a *set* of candidates and lets the caller decide
whether a question is needed -- it never silently picks the most popular pack.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.application.ports.repositories import ProductRepository
from app.domain.entities import Product
from app.domain.exceptions import ProductNotFound
from app.domain.value_objects import PackSize

# Size words a retailer actually uses. Mapped to a *relative* ordering within the
# matching family rather than to an absolute millilitre value, because "small" means
# 50 ml for Livon Serum and 200 ml for Parachute Coconut Oil.
_SIZE_WORDS: dict[str, str] = {
    "small": "smallest", "chhota": "smallest", "chota": "smallest",
    "chhoti": "smallest", "choti": "smallest", "mini": "smallest",
    "sachet": "smallest", "pouch": "smallest",
    "big": "largest", "bada": "largest", "bara": "largest", "badi": "largest",
    "large": "largest", "jumbo": "largest", "family": "largest",
    "medium": "middle", "regular": "middle", "normal": "middle",
}


# A measurement stated in the retailer's own words: "500 ml", "1 litre", "340g".
# Extracting this is what turns an ambiguous product name into one SKU, so it is the
# difference between asking a needless question and picking the wrong pack.
_PACK_IN_TEXT = re.compile(
    r"\b(\d+(?:[.,]\d+)?)\s*"
    r"(ml|mls|millilitre|milliliter|l|ltr|lt|litre|liter|litres|liters|"
    r"g|gm|gms|gram|grams|kg|kgs|kilo|kilos|kilogram)\b",
    re.IGNORECASE,
)

# Relative weight of the field a search token matched. A product name is what the
# retailer is naming; a category is a classification they probably did not mean to
# invoke.
_NAME_WEIGHT = 3
_BRAND_WEIGHT = 2
_CATEGORY_WEIGHT = 1

# Conversational filler that carries no product information. Left in, these dilute
# token matching enough that a noisy sentence can score a wrong SKU above the right
# one -- which is how "Parachute 500 ml ka stock kam hai" once resolved to hair cream.
_NOISE_WORDS = frozenset({
    "stock", "kam", "zyada", "jyada", "hai", "hain", "bhej", "bhejo", "bhejna",
    "bhejiye", "chahiye", "chaahiye", "piece", "pieces", "pcs", "unit", "units",
    "packet", "packets", "pack", "packs", "box", "boxes", "carton", "cartons",
    "case", "cases", "peti", "bottle", "bottles", "dabba", "wala", "wali", "wale",
    "please", "send", "give", "want", "need", "order", "karo", "kar", "kardo",
    "dijiye", "dena", "dedo", "likho", "likh", "aur", "mujhe", "hame", "hamein",
    "thoda", "thodi", "sirf", "bas", "itna", "itne", "jaisa", "jaise", "waisa",
})


@dataclass(frozen=True, slots=True)
class SkuResolution:
    """Outcome of turning a spoken product reference into SKUs."""

    query: str
    candidates: tuple[Product, ...] = field(default_factory=tuple)
    resolved: Product | None = None
    size_hint: str | None = None
    question: str | None = None
    # The pack size the retailer actually named, if any. Callers need it to know
    # whether a pack is still open to interpretation.
    stated_pack: str | None = None

    @property
    def is_resolved(self) -> bool:
        return self.resolved is not None

    @property
    def is_ambiguous(self) -> bool:
        return self.resolved is None and len(self.candidates) > 1

    @property
    def is_unknown(self) -> bool:
        return not self.candidates


class ProductCatalogService:
    def __init__(self, products: ProductRepository) -> None:
        self._products = products

    async def get(self, sku_id: str) -> Product:
        product = await self._products.get(sku_id)
        if product is None:
            raise ProductNotFound(f"no SKU {sku_id!r}", sku_id=sku_id)
        return product

    async def get_many(self, sku_ids: Sequence[str]) -> dict[str, Product]:
        return await self._products.get_many(sku_ids)

    async def all(self) -> Sequence[Product]:
        return await self._products.all()

    async def search(
        self, *, query: str | None = None, brand: str | None = None,
        category: str | None = None, pack_size: str | None = None, limit: int = 50,
    ) -> Sequence[Product]:
        return await self._products.search(
            query=query, brand=brand, category=category, pack_size=pack_size, limit=limit
        )

    async def resolve(self, text: str, *, pack_hint: str | None = None) -> SkuResolution:
        """Resolve a spoken product reference.

        Matching is deliberately layered -- exact SKU, then full name, then brand and
        token overlap -- so that the most specific interpretation wins and a vague one
        never overrides a precise one.
        """
        raw = (text or "").strip()
        if not raw:
            return SkuResolution(query=raw, question="Which product would you like?")

        catalogue = list(await self._products.all())
        lowered = raw.lower()

        # A literal SKU id settles it.
        exact_sku = next((p for p in catalogue if p.sku_id.lower() == lowered), None)
        if exact_sku is not None:
            return SkuResolution(query=raw, candidates=(exact_sku,), resolved=exact_sku)

        size_hint = next(
            (_SIZE_WORDS[token] for token in lowered.split() if token in _SIZE_WORDS), None
        )

        # A pack size the retailer actually said outranks any hint the caller passed:
        # their words are the evidence, the caller's hint is an inference.
        stated_pack, without_pack = self._extract_pack(lowered)
        pack_hint = stated_pack or pack_hint

        search_text = " ".join(
            token for token in without_pack.split() if token not in _SIZE_WORDS
        )

        candidates = self._match(catalogue, search_text or lowered)
        if not candidates:
            return SkuResolution(
                query=raw, size_hint=size_hint,
                question=f"I could not find {raw!r} in the catalogue. Which product did you mean?",
            )

        if pack_hint:
            narrowed = self._narrow_by_pack(candidates, pack_hint)
            if narrowed:
                candidates = narrowed

        if len(candidates) == 1:
            return SkuResolution(
                query=raw, candidates=tuple(candidates), resolved=candidates[0],
                size_hint=size_hint, stated_pack=stated_pack,
            )

        if size_hint:
            picked = self._apply_size_hint(candidates, size_hint)
            if picked is not None:
                return SkuResolution(
                    query=raw, candidates=tuple(candidates), resolved=picked,
                    size_hint=size_hint, stated_pack=stated_pack,
                )

        packs = ", ".join(dict.fromkeys(p.pack_size_raw for p in candidates))
        names = ", ".join(dict.fromkeys(p.product_name for p in candidates))
        question = (
            f"{names} comes in {packs}. Which pack would you like?"
            if len({p.product_name for p in candidates}) == 1
            else f"Did you mean {names}?"
        )
        return SkuResolution(
            query=raw, candidates=tuple(candidates), size_hint=size_hint,
            question=question, stated_pack=stated_pack,
        )

    def _match(self, catalogue: list[Product], text: str) -> list[Product]:
        text = text.strip()
        if not text:
            return []

        full_name = [p for p in catalogue if p.product_name.lower() == text]
        if full_name:
            return full_name

        substring = [p for p in catalogue if text in p.product_name.lower()]
        if substring:
            return substring

        brand = [p for p in catalogue if p.brand.lower() == text]
        if brand:
            return brand

        tokens = [
            token for token in text.split()
            if len(token) > 2 and token not in _NOISE_WORDS
        ]
        if not tokens:
            return []
        # Weighted, because the fields are not equally informative. "Parachute
        # Advansed Jasmine" sits in the *category* "Coconut Oil", so scoring name and
        # category alike makes "Parachute Coconut Oil" match all five Parachute SKUs
        # and turns a resolvable request into a needless question.
        scored: list[tuple[int, Product]] = []
        for product in catalogue:
            name = product.product_name.lower()
            brand = product.brand.lower()
            category = product.category.lower()
            score = 0
            for token in tokens:
                if token in name:
                    score += _NAME_WEIGHT
                elif token in brand:
                    score += _BRAND_WEIGHT
                elif token in category:
                    score += _CATEGORY_WEIGHT
            if score:
                scored.append((score, product))
        if not scored:
            return []
        best = max(score for score, _ in scored)
        return [product for score, product in scored if score == best]

    def _extract_pack(self, lowered: str) -> tuple[str | None, str]:
        """Pull a stated measurement out of the text, and return the text without it.

        Only the first is taken. A second measurement in the same breath -- "500 ml ka
        10 litre" -- is contradictory, and the right response to that is the question
        the caller will ask anyway, not a choice between the two.

        A measurement that matches no pack is not an error here: "10 litre Saffola
        Gold" is ten one-litre packs, and narrowing on a non-existent 10-litre pack
        simply finds nothing and leaves the family intact for the unit resolver.
        """
        match = _PACK_IN_TEXT.search(lowered)
        if match is None:
            return None, lowered
        pack = f"{match.group(1).replace(',', '.')} {match.group(2)}"
        remainder = (lowered[: match.start()] + " " + lowered[match.end():]).strip()
        return pack, remainder

    def _narrow_by_pack(self, candidates: list[Product], pack_hint: str) -> list[Product]:
        wanted = PackSize.parse(pack_hint)
        if wanted.is_measurable:
            exact = [
                p for p in candidates
                if p.pack.is_measurable and p.pack.base_quantity == wanted.base_quantity
            ]
            if exact:
                return exact
        hint = pack_hint.strip().lower().replace(" ", "")
        return [p for p in candidates if hint in p.pack_size_raw.lower().replace(" ", "")]

    def _apply_size_hint(self, candidates: list[Product], hint: str) -> Product | None:
        """"Small"/"big" only resolve within one product family.

        Across families they are meaningless -- the smallest "Parachute" is a 40 g
        sachet of something else entirely -- so this requires a single product name
        among the candidates before it will pick.
        """
        if len({p.product_name for p in candidates}) != 1:
            return None
        measurable = [p for p in candidates if p.pack.is_measurable]
        if len(measurable) < 2:
            return None
        ordered = sorted(measurable, key=lambda p: p.pack.base_quantity)
        if hint == "smallest":
            return ordered[0]
        if hint == "largest":
            return ordered[-1]
        if hint == "middle" and len(ordered) >= 3:
            return ordered[len(ordered) // 2]
        return None

    async def family_for(self, product: Product) -> list[Product]:
        """Every pack of the same product name -- the candidate set for unit conversion."""
        catalogue = await self._products.all()
        return [p for p in catalogue if p.product_name == product.product_name]

    async def larger_packs_than(self, product: Product) -> list[Product]:
        """Trade-up targets: same family, strictly bigger, same dimension."""
        family = await self.family_for(product)
        pack = product.pack
        if not pack.is_measurable:
            return []
        return sorted(
            (
                candidate for candidate in family
                if candidate.pack.is_measurable
                and candidate.pack.dimension is pack.dimension
                and candidate.pack.base_quantity > pack.base_quantity
            ),
            key=lambda c: c.pack.base_quantity,
        )
