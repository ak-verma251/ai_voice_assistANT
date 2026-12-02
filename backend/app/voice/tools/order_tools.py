"""Authenticated customer order status and 5-stage shipment tracking tools."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from .permission_manager import PermissionManager, SessionIdentity, ToolSpecMetadata
from .service_adapter import HunarLinkServiceAdapter

ORDER_ALLOWED_ROLES = ("CUSTOMER", "WHOLESALE_BUYER", "ADMIN")


class CheckOrderStatusArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: Optional[str] = Field(
        default=None,
        max_length=64,
        description="Specific HunarLink order ID (e.g. HL-ORD-2026-7814). Omit to list caller's recent orders.",
    )


class TrackShipmentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(
        ...,
        min_length=3,
        max_length=64,
        description="HunarLink order ID to retrieve 5-stage shipping progress and carrier tracking.",
    )


def _format_customer_order_summary(order: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": order["id"],
        "craft_title": order["craft_title"],
        "gi_tag": order["gi_tag"],
        "artisan_name": order["artisan_name"],
        "amount_inr": order["amount"],
        "status": order["status"],
        "stage_index": order["stage_index"],
        "payment_method": order["payment_method"],
        "escrow_status": order["escrow_status"],
        "order_date": order["order_date"],
        "estimated_delivery": order["estimated_delivery"],
    }


def build_order_tools(
    service: HunarLinkServiceAdapter,
    permission_manager: PermissionManager,
) -> List[ToolSpecMetadata]:
    """Create customer order and shipment tools enforcing strict ownership checks."""

    async def _check_order_status(
        args: CheckOrderStatusArgs,
        identity: SessionIdentity,
    ) -> Dict[str, Any]:
        if args.order_id:
            order = await service.get_order_by_id(args.order_id)
            if order is None:
                return {
                    "found": False,
                    "order_id": args.order_id,
                    "message": f"Order '{args.order_id}' was not found on your account.",
                }
            permission_manager.check_order_ownership(identity, order)
            return {
                "found": True,
                "order": _format_customer_order_summary(order),
            }

        assert identity.user_id is not None
        orders = await service.list_orders_for_buyer(identity.user_id)
        return {
            "count": len(orders),
            "orders": [_format_customer_order_summary(o) for o in orders],
        }

    async def _track_shipment(
        args: TrackShipmentArgs,
        identity: SessionIdentity,
    ) -> Dict[str, Any]:
        order = await service.get_order_by_id(args.order_id)
        if order is None:
            return {
                "found": False,
                "order_id": args.order_id,
                "message": f"Order '{args.order_id}' was not found on your account.",
            }
        permission_manager.check_order_ownership(identity, order)

        stages = service.get_order_stages()
        current_idx = int(order.get("stage_index", 0))
        timeline = [
            {"step": idx + 1, "stage": name, "completed": idx <= current_idx, "current": idx == current_idx}
            for idx, name in enumerate(stages)
        ]
        tracking = order.get("tracking")
        return {
            "found": True,
            "order_id": order["id"],
            "craft_title": order["craft_title"],
            "current_status": order["status"],
            "estimated_delivery": order["estimated_delivery"],
            "escrow_status": order["escrow_status"],
            "timeline": timeline,
            "has_tracking_data": tracking is not None,
            "tracking": tracking,
            "tracking_note": (
                None
                if tracking
                else "Shipment carrier tracking will appear once the artisan packs the craft at Stage 3 (Packed at Loom)."
            ),
        }

    return [
        ToolSpecMetadata(
            name="check_order_status",
            description="Check status, GI verification progress, and escrow status for the signed-in buyer's order(s).",
            args_model=CheckOrderStatusArgs,
            allowed_roles=ORDER_ALLOWED_ROLES,
            requires_auth=True,
            ownership_scope="buyer_order",
            handler=_check_order_status,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="track_shipment",
            description="Retrieve 5-stage HunarLink Escrow progress and insured courier tracking details for the buyer's order.",
            args_model=TrackShipmentArgs,
            allowed_roles=ORDER_ALLOWED_ROLES,
            requires_auth=True,
            ownership_scope="buyer_order",
            handler=_track_shipment,  # type: ignore[arg-type]
        ),
    ]
