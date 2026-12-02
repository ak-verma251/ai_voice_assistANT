"""Wholesale product discovery, bulk pricing, requirement collection, and confirmed RFQ creation."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .permission_manager import SessionIdentity, ToolPermissionError, ToolSpecMetadata
from .service_adapter import HunarLinkServiceAdapter

PUBLIC_ROLES = ("GUEST", "CUSTOMER", "SELLER", "WHOLESALE_BUYER", "ADMIN")
RFQ_SUBMIT_ROLES = ("CUSTOMER", "WHOLESALE_BUYER", "SELLER", "ADMIN")


class SearchWholesaleArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Optional[str] = Field(default=None, max_length=120)
    category: Optional[str] = Field(default=None, max_length=80)
    max_moq: Optional[int] = Field(default=None, ge=1, le=1000)
    limit: int = Field(default=5, ge=1, le=10)


class GetBulkProductInfoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    listing_id: Optional[str] = Field(default=None, max_length=64, description="Wholesale listing ID like ws-01 or title.")
    product_id: Optional[str] = Field(default=None, max_length=64, description="Retail product ID for bulk MOQ quote.")
    quantity: int = Field(default=10, ge=1, le=10000)

    @model_validator(mode="after")
    def _require_ref(self) -> "GetBulkProductInfoArgs":
        if not (self.listing_id and self.listing_id.strip()) and not (self.product_id and self.product_id.strip()):
            raise ValueError("Provide listing_id or product_id to calculate bulk wholesale pricing.")
        return self


class CollectWholesaleRequirementsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    listing_id: Optional[str] = Field(default=None, max_length=64)
    quantity: Optional[int] = Field(default=None, ge=1, le=10000)
    organization: Optional[str] = Field(default=None, max_length=160)
    contact_name: Optional[str] = Field(default=None, max_length=120)
    delivery_location: Optional[str] = Field(default=None, max_length=160)
    buyer_role_type: Literal["bulk_buyer", "local_seller"] = "bulk_buyer"
    notes: str = Field(default="", max_length=500)


class CreateWholesaleEnquiryArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    listing_id: str = Field(..., min_length=2, max_length=64)
    quantity: int = Field(..., ge=1, le=10000)
    organization: str = Field(..., min_length=2, max_length=160)
    contact_name: str = Field(..., min_length=2, max_length=120)
    delivery_location: str = Field(..., min_length=2, max_length=160)
    buyer_role_type: Literal["bulk_buyer", "local_seller"] = "bulk_buyer"
    notes: str = Field(default="", max_length=500)
    confirm: bool = Field(
        default=False,
        description="Must only be true after the user explicitly confirmed the summarized RFQ details.",
    )


def build_wholesale_tools(service: HunarLinkServiceAdapter) -> List[ToolSpecMetadata]:
    """Create HunarLink B2B wholesale discovery, quotation, and confirmed RFQ submission tools."""

    async def _search_wholesale(args: SearchWholesaleArgs, _id: SessionIdentity) -> Dict[str, Any]:
        items = await service.search_wholesale_products(
            query=args.query,
            category=args.category,
            max_moq=args.max_moq,
            limit=args.limit,
        )
        return {
            "count": len(items),
            "listings": items,
        }

    async def _get_bulk_info(args: GetBulkProductInfoArgs, _id: SessionIdentity) -> Dict[str, Any]:
        info = await service.get_bulk_product_info(
            listing_id=args.listing_id,
            product_id=args.product_id,
            quantity=args.quantity,
        )
        if info is None:
            return {"found": False, "message": "Matching wholesale craft listing was not found."}
        return {"found": True, "bulk_info": info}

    async def _collect_requirements(
        args: CollectWholesaleRequirementsArgs,
        identity: SessionIdentity,
    ) -> Dict[str, Any]:
        session_key = identity.session_id or "default"
        updates = {
            "listing_id": args.listing_id,
            "quantity": args.quantity,
            "organization": args.organization,
            "contact_name": args.contact_name,
            "delivery_location": args.delivery_location,
            "buyer_role_type": args.buyer_role_type,
            "notes": args.notes or None,
        }
        draft = service.update_wholesale_draft(session_key, updates)

        required_fields = ["listing_id", "quantity", "organization", "contact_name", "delivery_location"]
        missing = [f for f in required_fields if not draft.get(f)]

        estimate = None
        if draft.get("listing_id"):
            estimate = await service.get_bulk_product_info(
                listing_id=str(draft["listing_id"]),
                product_id=str(draft["listing_id"]),
                quantity=int(draft.get("quantity") or 10),
            )
            if estimate and draft.get("quantity") and not estimate.get("moq_satisfied"):
                missing.append(f"quantity (minimum MOQ is {estimate['moq']} units)")

        ready = len(missing) == 0 and estimate is not None
        response: Dict[str, Any] = {
            "draft": draft,
            "missing_fields": missing,
            "ready_to_confirm": ready,
            "estimate": estimate,
        }
        if ready:
            if identity.authenticated:
                response["_arm_confirmation"] = {
                    "tool_name": "create_wholesale_enquiry",
                    "validated_args": {
                        "listing_id": estimate["id"],
                        "quantity": int(draft["quantity"]),
                        "organization": draft["organization"],
                        "contact_name": draft["contact_name"],
                        "delivery_location": draft["delivery_location"],
                        "buyer_role_type": draft.get("buyer_role_type", "bulk_buyer"),
                    },
                    "summary": (
                        f"Submit wholesale RFQ for {draft['quantity']} units of {estimate['title']} "
                        f"(estimated total ₹{estimate['estimated_total_inr']:,}) for {draft['organization']} "
                        f"delivered to {draft['delivery_location']}"
                    ),
                }
                response["confirmation_instruction"] = (
                    "All wholesale details are complete. Summarize the quote and ask the user for explicit confirmation before calling create_wholesale_enquiry."
                )
            else:
                response["requires_auth_to_submit"] = True
                response["confirmation_instruction"] = (
                    "All wholesale details are prepared, but the user must sign in before submitting a formal RFQ."
                )
        return response

    async def _precheck_wholesale_enquiry(
        args: CreateWholesaleEnquiryArgs,
        _identity: SessionIdentity,
    ) -> str:
        quote = await service.get_bulk_product_info(
            listing_id=args.listing_id,
            product_id=args.listing_id,
            quantity=args.quantity,
        )
        if quote is None:
            raise ToolPermissionError(
                f"Wholesale listing '{args.listing_id}' was not found.",
                code="wholesale_listing_not_found",
            )
        moq = int(quote.get("moq", 10))
        if args.quantity < moq:
            raise ToolPermissionError(
                f"Requested quantity {args.quantity} is below MOQ of {moq} units for '{quote['title']}'.",
                code="moq_not_met",
            )
        target = (
            quote.get("target_artisan", "specified artisan")
            if args.buyer_role_type == "bulk_buyer"
            else "HunarLink Admin Desk"
        )
        return (
            f"Submit wholesale RFQ for {args.quantity} units of {quote['title']} "
            f"(estimated total ₹{quote['estimated_total_inr']:,}) for {args.organization} "
            f"delivered to {args.delivery_location}, routed to {target}"
        )

    async def _create_wholesale_enquiry(
        args: CreateWholesaleEnquiryArgs,
        identity: SessionIdentity,
    ) -> Dict[str, Any]:
        assert identity.user_id is not None
        try:
            record = await service.create_wholesale_enquiry(
                buyer_user_id=identity.user_id,
                listing_id=args.listing_id,
                quantity=args.quantity,
                organization=args.organization,
                contact_name=args.contact_name,
                delivery_location=args.delivery_location,
                buyer_role_type=args.buyer_role_type,
                notes=args.notes,
            )
        except ValueError as exc:
            raise ToolPermissionError(str(exc), code="invalid_wholesale_request") from exc

        return {
            "success": True,
            "listing_id": record["listing_id"],
            "enquiry": record,
        }

    return [
        ToolSpecMetadata(
            name="search_wholesale_products",
            description="Search B2B wholesale Jammu and Kashmir craft bulk lots and check Minimum Order Quantities (MOQ).",
            args_model=SearchWholesaleArgs,
            allowed_roles=PUBLIC_ROLES,
            handler=_search_wholesale,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="get_bulk_product_info",
            description="Get tiered volume pricing, MOQ requirements, lead time, and direct artisan routing for bulk quantities.",
            args_model=GetBulkProductInfoArgs,
            allowed_roles=PUBLIC_ROLES,
            handler=_get_bulk_info,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="collect_wholesale_requirements",
            description="Validate and track wholesale RFQ requirements (listing_id, quantity, organization, contact_name, delivery_location) and compute estimated quote before asking confirmation.",
            args_model=CollectWholesaleRequirementsArgs,
            allowed_roles=PUBLIC_ROLES,
            handler=_collect_requirements,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="create_wholesale_enquiry",
            description="Submit a formal wholesale RFQ enquiry to the specified HunarLink artisan or admin workflow. Always asks for explicit user confirmation first.",
            args_model=CreateWholesaleEnquiryArgs,
            allowed_roles=RFQ_SUBMIT_ROLES,
            requires_auth=True,
            ownership_scope="authenticated_user",
            is_consequential=True,
            precheck_and_summarize=_precheck_wholesale_enquiry,  # type: ignore[arg-type]
            handler=_create_wholesale_enquiry,  # type: ignore[arg-type]
        ),
    ]
