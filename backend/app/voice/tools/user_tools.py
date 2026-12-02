"""Customer policy explanation and authenticated user profile summary tools."""

from __future__ import annotations

from typing import Any, Dict, List, Literal

from pydantic import BaseModel, ConfigDict

from .permission_manager import SessionIdentity, ToolSpecMetadata
from .service_adapter import HunarLinkServiceAdapter

PUBLIC_ROLES = ("GUEST", "CUSTOMER", "SELLER", "WHOLESALE_BUYER", "ADMIN")
AUTH_ROLES = ("CUSTOMER", "SELLER", "WHOLESALE_BUYER", "ADMIN")


class ExplainPoliciesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: Literal[
        "all",
        "returns",
        "cancellation",
        "escrow",
        "gi_verification",
        "shipping",
        "privacy",
    ] = "all"


class GetUserProfileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


def build_user_tools(service: HunarLinkServiceAdapter) -> List[ToolSpecMetadata]:
    """Create HunarLink policy Q&A and self-scoped user profile tools."""

    async def _explain_policies(args: ExplainPoliciesArgs, _id: SessionIdentity) -> Dict[str, Any]:
        return await service.get_policies(args.topic)

    async def _get_user_profile(_args: GetUserProfileArgs, identity: SessionIdentity) -> Dict[str, Any]:
        assert identity.user_id is not None
        profile = await service.get_user_profile(identity.user_id)
        if profile is None:
            return {
                "user_id": identity.user_id,
                "display_name": identity.display_name or "Collector",
                "role": identity.role,
                "roles": list(identity.roles),
            }
        # Never expose passwords or raw private identifiers beyond safe self-summary
        return {
            "user_id": profile["user_id"],
            "first_name": profile.get("first_name"),
            "last_name": profile.get("last_name"),
            "role": profile.get("role", identity.role),
            "city": profile.get("city"),
            "bio": profile.get("bio"),
        }

    return [
        ToolSpecMetadata(
            name="explain_policies",
            description="Explain HunarLink policies: 7-day returns & GI Authenticity Refund Guarantee, cancellations before dispatch, Escrow payments, 3-Step Jammu & Kashmir Verification, shipping, or privacy.",
            args_model=ExplainPoliciesArgs,
            allowed_roles=PUBLIC_ROLES,
            handler=_explain_policies,  # type: ignore[arg-type]
        ),
        ToolSpecMetadata(
            name="get_user_profile",
            description="Retrieve the signed-in caller's own HunarLink profile summary and role.",
            args_model=GetUserProfileArgs,
            allowed_roles=AUTH_ROLES,
            requires_auth=True,
            ownership_scope="authenticated_user",
            handler=_get_user_profile,  # type: ignore[arg-type]
        ),
    ]
