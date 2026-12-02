"""Authenticated artisan/seller tools bound strictly to caller's verified seller_id."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from .permission_manager import SessionIdentity, ToolPermissionError, ToolSpecMetadata
from .service_adapter import HunarLinkServiceAdapter

SELLER_ROLES = ("SELLER", "ADMIN")
PUBLIC_ROLES = ("GUEST", "CUSTOMER", "SELLER", "WHOLESALE_BUYER", "ADMIN")


class EmptySellerArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SellerListingsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Optional[str] = Field(default=None, max_length=80)


class SellerSalesStatsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: Literal["all_time", "last_30_days"] = "all_time"


class SellerInventoryArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    low_stock_only: bool = False


async def _require_seller_record(
    service: HunarLinkServiceAdapter,
    identity: SessionIdentity,
) -> Dict[str, Any]:
    seller_id = identity.seller_id
    if not seller_id:
        raise ToolPermissionError(
            "No seller profile is associated with this account.",
            code="seller_profile_required",
            requires_auth=True,
            required_roles=("SELLER",),
        )
    seller = await service.get_seller_profile(seller_id)
    if seller is None:
        raise ToolPermissionError(
            "Your seller profile could not be found in the artisan registry.",
            code="seller_profile_not_found",
        )
    return seller


def build_seller_tools(service: HunarLinkServiceAdapter) -> List[ToolSpecMetadata]:
    """Create 7 HunarLink artisan/seller tools strictly scoped to authenticated `seller_id`."""

    async def _get_seller_profile(_args: EmptySellerArgs, identity: SessionIdentity) -> Dict[str, Any]:
        seller = await _require_seller_record(service, identity)
        return {
            "seller_id": seller["seller_id"],
            "artisan_name": seller["artisan_name"],
            "atelier_name": seller["atelier_name"],
            "primary_craft": seller["primary_craft"],
            "cluster": seller["cluster"],
            "gi_badge": seller["gi_badge"],
            "commission_rate_pct": seller["commission_rate_pct"],
            "verification_status": seller["verification"]["status"],
        }

    async def _get_seller_listings(args: SellerListingsArgs, identity: SessionIdentity) -> Dict[str, Any]:
        seller = await _require_seller_record(service, identity)
        listings = await service.get_seller_listings(seller["seller_id"], category=args.category)
        return {
            "seller_id": seller["seller_id"],
            "count": len(listings),
            "listings": [
                {
                    "id": p["id"],
                    "title": p["title"],
                    "category": p["category"],
                    "price_inr": p["price"],
                    "gi_number": p["gi_number"],
                    "stock": p["stock"],
                    "rating": p.get("rating"),
                }
                for p in listings
            ],
        }

    async def _get_seller_sales_stats(args: SellerSalesStatsArgs, identity: SessionIdentity) -> Dict[str, Any]:
        seller = await _require_seller_record(service, identity)
        stats = seller["sales_stats"].get(args.period, seller["sales_stats"]["all_time"])
        return {
            "seller_id": seller["seller_id"],
            "atelier_name": seller["atelier_name"],
            "period": args.period,
            **stats,
        }

    async def _get_seller_order_stats(_args: EmptySellerArgs, identity: SessionIdentity) -> Dict[str, Any]:
        seller = await _require_seller_record(service, identity)
        return {
            "seller_id": seller["seller_id"],
            "atelier_name": seller["atelier_name"],
            **seller["order_stats"],
        }

    async def _get_seller_inventory(args: SellerInventoryArgs, identity: SessionIdentity) -> Dict[str, Any]:
        seller = await _require_seller_record(service, identity)
        items = await service.get_seller_inventory(seller["seller_id"], low_stock_only=args.low_stock_only)
        return {
            "seller_id": seller["seller_id"],
            "low_stock_only": args.low_stock_only,
            "count": len(items),
            "inventory": items,
        }

    async def _explain_listing_procedures(_args: EmptySellerArgs, _identity: SessionIdentity) -> Dict[str, Any]:
        return service.get_listing_procedures()

    async def _get_seller_verification_status(
        _args: EmptySellerArgs, identity: SessionIdentity
    ) -> Dict[str, Any]:
        seller = await _require_seller_record(service, identity)
        return {
            "seller_id": seller["seller_id"],
            "artisan_name": seller["artisan_name"],
            "gi_badge": seller["gi_badge"],
            **seller["verification"],
        }

    return [
        ToolSpecMetadata(
            name="get_seller_profile",
            description="Get authenticated artisan seller profile, atelier name, guild cluster, and 0% commission status.",
            args_model=EmptySellerArgs,
            allowed_roles=SELLER_ROLES,
            requires_auth=True,
            ownership_scope="seller_self",
            handler=_get_seller_profile,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="get_seller_listings",
            description="Get craft listings owned by the signed-in artisan/seller, optionally filtered by category.",
            args_model=SellerListingsArgs,
            allowed_roles=SELLER_ROLES,
            requires_auth=True,
            ownership_scope="seller_self",
            handler=_get_seller_listings,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="get_seller_sales_stats",
            description="Get revenue/sales statistics and direct payout metrics exclusively for the signed-in seller.",
            args_model=SellerSalesStatsArgs,
            allowed_roles=SELLER_ROLES,
            requires_auth=True,
            ownership_scope="seller_self",
            handler=_get_seller_sales_stats,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="get_seller_order_stats",
            description="Get fulfillment counts (pending dispatches, in transit, delivered) exclusively for the signed-in seller.",
            args_model=EmptySellerArgs,
            allowed_roles=SELLER_ROLES,
            requires_auth=True,
            ownership_scope="seller_self",
            handler=_get_seller_order_stats,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="get_seller_inventory",
            description="Get stock levels and low-stock alerts exclusively for the signed-in seller's listings.",
            args_model=SellerInventoryArgs,
            allowed_roles=SELLER_ROLES,
            requires_auth=True,
            ownership_scope="seller_self",
            handler=_get_seller_inventory,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="explain_listing_procedures",
            description="Explain step-by-step how HunarLink artisans register, complete GI verification, and list crafts.",
            args_model=EmptySellerArgs,
            allowed_roles=PUBLIC_ROLES,
            requires_auth=False,
            ownership_scope="public",
            handler=_explain_listing_procedures,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="get_seller_verification_status",
            description="Get 3-Step Jammu & Kashmir Verification & GI certification status exclusively for the signed-in seller.",
            args_model=EmptySellerArgs,
            allowed_roles=SELLER_ROLES,
            requires_auth=True,
            ownership_scope="seller_self",
            handler=_get_seller_verification_status,  # type: ignore[arg-type]
        ),
    ]
