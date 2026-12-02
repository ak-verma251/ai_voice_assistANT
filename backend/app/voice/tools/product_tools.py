"""Customer product discovery, comparison, region lookup, and verified Q&A tools."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .permission_manager import SessionIdentity, ToolSpecMetadata
from .service_adapter import HunarLinkServiceAdapter

PUBLIC_ROLES = ("GUEST", "CUSTOMER", "SELLER", "WHOLESALE_BUYER", "ADMIN")


class SearchProductsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, max_length=120, description="Search keywords, craft name, artisan, or GI tag.")
    category: Optional[str] = Field(default=None, max_length=80, description="Optional craft category filter.")
    region: Optional[str] = Field(default=None, max_length=80, description="Optional Jammu & Kashmir cluster or district.")
    min_price: Optional[int] = Field(default=None, ge=0, le=10_000_000)
    max_price: Optional[int] = Field(default=None, ge=0, le=10_000_000)
    limit: int = Field(default=5, ge=1, le=10)


class FindByCategoryArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str = Field(..., min_length=2, max_length=80, description="Craft guild/category (e.g. Pashmina & Cashmere, Walnut Woodcraft).")
    sort_by: Literal["rating_desc", "price_asc", "price_desc"] = "rating_desc"
    limit: int = Field(default=5, ge=1, le=10)


class FindByPriceRangeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_price: int = Field(default=0, ge=0, le=10_000_000)
    max_price: int = Field(..., ge=1, le=10_000_000)
    category: Optional[str] = Field(default=None, max_length=80)
    limit: int = Field(default=5, ge=1, le=10)

    @model_validator(mode="after")
    def _check_bounds(self) -> "FindByPriceRangeArgs":
        if self.max_price < self.min_price:
            raise ValueError("max_price must be greater than or equal to min_price.")
        return self


class GetProductDetailsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: Optional[str] = Field(default=None, max_length=64, description="HunarLink product ID or GI number.")
    query: Optional[str] = Field(default=None, max_length=120, description="Craft name if product_id is unknown.")

    @model_validator(mode="after")
    def _require_identifier(self) -> "GetProductDetailsArgs":
        if not (self.product_id and self.product_id.strip()) and not (self.query and self.query.strip()):
            raise ValueError("Provide either product_id or query to look up product details.")
        return self


class CompareProductsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_ids: List[str] = Field(
        ...,
        min_length=2,
        max_length=4,
        description="Two to four product IDs or product names to compare.",
    )


class FindArtisanByRegionArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    region: str = Field(..., min_length=2, max_length=80, description="Region or district in Jammu and Kashmir such as Jammu, Basohli, Samba, Anantnag, Srinagar, Kanihama, Budgam, Zadibal, Baramulla.")
    category: Optional[str] = Field(default=None, max_length=80)
    limit: int = Field(default=5, ge=1, le=10)


def _summarize_product(item: Dict[str, Any]) -> Dict[str, Any]:
    artisan = item.get("artisan") or {}
    return {
        "id": item["id"],
        "title": item["title"],
        "category": item["category"],
        "price_inr": item["price"],
        "original_price_inr": item.get("original_price"),
        "gi_certified": item.get("gi_certified", True),
        "gi_number": item.get("gi_number"),
        "cluster": item.get("cluster"),
        "district": item.get("district"),
        "artisan_name": artisan.get("name"),
        "rating": item.get("rating"),
        "stock": item.get("stock"),
    }


def build_product_tools(service: HunarLinkServiceAdapter) -> List[ToolSpecMetadata]:
    """Create customer product discovery and verified product Q&A tool definitions."""

    async def _search_products(args: SearchProductsArgs, _id: SessionIdentity) -> Dict[str, Any]:
        hits = await service.search_products(
            query=args.query,
            category=args.category,
            region=args.region,
            min_price=args.min_price,
            max_price=args.max_price,
            limit=args.limit,
        )
        return {
            "count": len(hits),
            "products": [_summarize_product(p) for p in hits],
        }

    async def _find_by_category(args: FindByCategoryArgs, _id: SessionIdentity) -> Dict[str, Any]:
        hits = await service.search_products(
            category=args.category,
            sort_by=args.sort_by,
            limit=args.limit,
        )
        return {
            "category": args.category,
            "count": len(hits),
            "products": [_summarize_product(p) for p in hits],
        }

    async def _find_by_price_range(args: FindByPriceRangeArgs, _id: SessionIdentity) -> Dict[str, Any]:
        hits = await service.search_products(
            category=args.category,
            min_price=args.min_price,
            max_price=args.max_price,
            sort_by="price_asc",
            limit=args.limit,
        )
        return {
            "min_price_inr": args.min_price,
            "max_price_inr": args.max_price,
            "count": len(hits),
            "products": [_summarize_product(p) for p in hits],
        }

    async def _get_product_details(args: GetProductDetailsArgs, _id: SessionIdentity) -> Dict[str, Any]:
        prod = await service.get_product_details(product_id=args.product_id, query=args.query)
        if prod is None:
            return {"found": False, "message": "No matching HunarLink craft was found."}
        return {
            "found": True,
            "product": {
                **_summarize_product(prod),
                "description": prod.get("description"),
                "specs": prod.get("specs", {}),
                "care_instructions": prod.get("care_instructions"),
                "artisan": prod.get("artisan", {}),
                "reviews_count": prod.get("reviews_count"),
            },
        }

    async def _compare_products(args: CompareProductsArgs, _id: SessionIdentity) -> Dict[str, Any]:
        items = await service.get_products_for_comparison(args.product_ids)
        return {
            "count": len(items),
            "products": [
                {
                    **_summarize_product(p),
                    "specs": p.get("specs", {}),
                    "care_instructions": p.get("care_instructions"),
                }
                for p in items
            ],
        }

    async def _find_artisan_by_region(args: FindArtisanByRegionArgs, _id: SessionIdentity) -> Dict[str, Any]:
        hits = await service.search_products(
            region=args.region,
            category=args.category,
            limit=args.limit,
        )
        return {
            "region": args.region,
            "count": len(hits),
            "products": [_summarize_product(p) for p in hits],
        }

    return [
        ToolSpecMetadata(
            name="search_products",
            description="Search verified GI-certified Jammu and Kashmir crafts by keywords, category, district/region, or price bounds.",
            args_model=SearchProductsArgs,
            allowed_roles=PUBLIC_ROLES,
            handler=_search_products,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="find_products_by_category",
            description="List verified crafts filtered by HunarLink craft category (Pashmina & Cashmere, Walnut Woodcraft, Kani Jamawar & Sozni, Papier-Mâché, Kashmiri Silk Rugs).",
            args_model=FindByCategoryArgs,
            allowed_roles=PUBLIC_ROLES,
            handler=_find_by_category,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="find_products_by_price_range",
            description="Find crafts within an INR budget range (min_price to max_price), optionally filtered by category.",
            args_model=FindByPriceRangeArgs,
            allowed_roles=PUBLIC_ROLES,
            handler=_find_by_price_range,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="get_product_details",
            description="Retrieve full verified specs, GI Seal number, artisan origin, stock, materials, and care instructions for a product.",
            args_model=GetProductDetailsArgs,
            allowed_roles=PUBLIC_ROLES,
            handler=_get_product_details,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="compare_products",
            description="Compare 2 to 4 HunarLink craft products side by side across price, materials, GI tag, artisan cluster, and stock.",
            args_model=CompareProductsArgs,
            allowed_roles=PUBLIC_ROLES,
            handler=_compare_products,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="find_artisan_products_by_region",
            description="Discover authentic crafts and master artisans across Jammu and Kashmir clusters (Jammu, Basohli, Samba, Anantnag, Srinagar, Kanihama, Budgam, Zadibal, Baramulla).",
            args_model=FindArtisanByRegionArgs,
            allowed_roles=PUBLIC_ROLES,
            handler=_find_artisan_by_region,  # type: ignore[arg-type]
        ),
    ]
