"""Catalogue search and distributor stock."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.api.deps import ServicesDep
from app.api.v1.schemas import ProductItem, ProductListResponse

router = APIRouter(tags=["products"])


def _item(product: Any) -> ProductItem:
    return ProductItem(
        sku_id=product.sku_id,
        brand=product.brand,
        product_name=product.product_name,
        pack_size=product.pack_size_raw,
        display_name=product.display_name,
        category=product.category,
        selling_unit=product.selling_unit,
        mrp_inr=product.mrp.to_display(),
        billing_price_inr=product.billing_price.to_display(),
        moq_units=product.moq_units,
    )


@router.get("/products", response_model=ProductListResponse)
async def list_products(
    services: ServicesDep,
    query: Annotated[str | None, Query(max_length=120)] = None,
    brand: Annotated[str | None, Query(max_length=64)] = None,
    category: Annotated[str | None, Query(max_length=64)] = None,
    pack_size: Annotated[str | None, Query(max_length=32)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ProductListResponse:
    products = await services.catalog.search(
        query=query, brand=brand, category=category, pack_size=pack_size, limit=limit
    )
    return ProductListResponse(
        items=[_item(product) for product in products], total=len(products)
    )


@router.get("/products/{sku_id}")
async def get_product(sku_id: str, services: ServicesDep) -> dict[str, Any]:
    product = await services.catalog.get(sku_id)
    return _item(product).model_dump()


@router.get("/distributors/{distributor_id}/inventory")
async def inventory(
    distributor_id: str,
    services: ServicesDep,
    sku_ids: Annotated[list[str] | None, Query()] = None,
) -> dict[str, Any]:
    """Stock at one distributor.

    With no ``sku_ids`` this returns the whole catalogue's position, which is what the
    console needs to colour every recommendation card at once.
    """
    if not sku_ids:
        sku_ids = [product.sku_id for product in await services.catalog.all()]

    views = await services.inventory.get_many(distributor_id, sku_ids)
    return {
        "distributor_id": distributor_id,
        "as_of_date": services.clock.as_of().isoformat(),
        "items": [views[sku_id].to_dict() for sku_id in sku_ids],
    }
