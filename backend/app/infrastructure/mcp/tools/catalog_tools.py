"""Catalogue search and stock lookup.

``check_inventory`` is the only route to an availability claim. It is deliberately
possible for it to answer "I cannot confirm this": a stale snapshot returns
``availability_confirmed: false`` with zero orderable units rather than an optimistic
guess, because the expensive failure is promising stock that is not there.

A SKU code that is not in the catalogue is a different answer again, and gets a
different shape: ``UNKNOWN_SKU``, with no stock figures at all. Reporting it as zero
units invites the opposite expensive failure -- telling a retailer a product is
unavailable when the only thing actually missing was a correctly spelled id.
"""

from __future__ import annotations

from typing import Any

from app.infrastructure.mcp.tool_registry import ToolContext, registry


def _product_dict(product: Any) -> dict[str, Any]:
    return {
        "sku_id": product.sku_id,
        "brand": product.brand,
        "product_name": product.product_name,
        "pack_size": product.pack_size_raw,
        "display_name": product.display_name,
        "category": product.category,
        "selling_unit": product.selling_unit,
        "mrp_inr": product.mrp.to_display(),
        "billing_price_inr": product.billing_price.to_display(),
        "moq_units": product.moq_units,
    }


@registry.register("search_products")
async def search_products(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    query = arguments.get("query")
    products = await context.services.catalog.search(
        query=query,
        brand=arguments.get("brand"),
        category=arguments.get("category"),
        pack_size=arguments.get("pack_size"),
        limit=arguments.get("limit") or 20,
    )
    payload: dict[str, Any] = {
        "count": len(products),
        "products": [_product_dict(product) for product in products],
    }

    if query:
        # The same text run through the resolver the order path uses, so the agent sees
        # in advance whether this phrase would identify one SKU or force a question.
        resolution = await context.services.catalog.resolve(query)
        if resolution.is_resolved:
            payload["resolves_to"] = resolution.resolved.sku_id
            if not products:
                # The literal search is a substring match and the resolver is not:
                # "Saffola Honey 500 g" finds nothing, because the product's name is
                # "Saffola Honey" and "500 g" is its pack size. Returning count 0
                # beside resolves_to P019 is a contradiction, and an agent that reads
                # the zero goes looking for a SKU code to invent. The resolver found
                # the product; say so.
                payload["products"] = [_product_dict(resolution.resolved)]
                payload["count"] = 1
                payload["matched_by"] = "resolver"
        elif resolution.is_ambiguous:
            payload["ambiguous"] = True
            payload["ambiguity_question"] = resolution.question
            payload["candidate_sku_ids"] = [
                candidate.sku_id for candidate in resolution.candidates
            ]
        elif resolution.is_unknown:
            payload["unknown_product"] = True
            payload["note"] = (
                "Nothing in the catalogue matches that. Say we do not carry it rather "
                "than substituting something similar without asking."
            )
    return payload


@registry.register("check_inventory")
async def check_inventory(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    sku_ids = list(arguments.get("sku_ids") or [])
    products = await context.services.catalog.get_many(sku_ids)

    # A SKU that is not in the catalogue has no stock answer, and must not be given
    # one. Left to the ordinary path it would come back as zero units -- which reads
    # exactly like "out of stock" and has been told to a retailer as such, about a
    # product with 41 units on the shelf, because the id had been guessed rather than
    # looked up. "I do not know this code" and "there are none" are different answers
    # and are kept structurally apart here, not left to the model to tell apart.
    unknown = [sku_id for sku_id in sku_ids if sku_id not in products]
    known = [sku_id for sku_id in sku_ids if sku_id in products]

    if unknown and not known:
        return {
            "checked": False,
            "reason_code": "UNKNOWN_SKU",
            "unknown_sku_ids": unknown,
            "next_step": (
                f"{', '.join(unknown)} is not a SKU in this catalogue, so there is no "
                f"stock answer for it -- this is NOT out of stock, and saying so to "
                f"the retailer would be false. SKU codes cannot be guessed or "
                f"constructed. Call search_products with the product's name to get "
                f"the real sku_id, then check that."
            ),
        }

    views = await context.services.inventory.get_many(context.distributor_id, known)

    items = []
    for sku_id in known:
        entry = views[sku_id].to_dict()
        product = products[sku_id]
        entry["display_name"] = product.display_name
        entry["selling_unit"] = product.selling_unit
        items.append(entry)

    unavailable = [
        item["sku_id"] for item in items if item["max_orderable_units"] == 0
    ]
    payload: dict[str, Any] = {
        "distributor_id": context.distributor_id,
        "as_of_date": context.services.clock.as_of().isoformat(),
        "items": items,
        "unorderable_sku_ids": unavailable,
        "note": (
            "max_orderable_units is the ceiling you may accept for each SKU. Zero "
            "means do not take an order for it at all."
        ),
    }
    if unknown:
        payload["unknown_sku_ids"] = unknown
        payload["next_step"] = (
            f"No stock was checked for {', '.join(unknown)}: those are not SKU codes "
            f"in this catalogue. They are not out of stock -- they are unknown. Use "
            f"search_products to find the real sku_id before saying anything about "
            f"them."
        )
    return payload
