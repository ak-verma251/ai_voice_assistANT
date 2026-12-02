"""Central whitelisted HunarLink tool registry and secure execution gateway."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Literal, Optional, Sequence

from ..brain.llm_interface import ToolCall, ToolDefinition, ToolResultMessage
from ..config import VoiceSettings, get_voice_settings
from .order_tools import build_order_tools
from .permission_manager import (
    PermissionManager,
    SessionIdentity,
    ToolAuditEntry,
    ToolPermissionError,
    ToolSpecMetadata,
    VoiceAuthError,
)
from .product_tools import build_product_tools
from .seller_tools import build_seller_tools
from .service_adapter import HunarLinkServiceAdapter
from .user_tools import build_user_tools
from .wholesale_tools import build_wholesale_tools

logger = logging.getLogger(__name__)

AuditDecision = Literal["allowed", "denied", "confirmation_required", "validation_failed", "failed"]


def _clean_json_schema(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Produce clean OpenAPI-friendly JSON schema without non-essential Pydantic metadata."""
    cleaned = dict(schema)
    cleaned.pop("title", None)
    props = cleaned.get("properties")
    if isinstance(props, dict):
        new_props: Dict[str, Any] = {}
        for key, prop in props.items():
            if isinstance(prop, dict):
                p_copy = dict(prop)
                p_copy.pop("title", None)
                new_props[key] = p_copy
            else:
                new_props[key] = prop
        cleaned["properties"] = new_props
    return cleaned


class HunarLinkToolRegistry:
    """Whitelisted tool registry enforcing RBAC, schema validation, confirmation, and audit logs."""

    def __init__(
        self,
        *,
        service_adapter: Optional[HunarLinkServiceAdapter] = None,
        permission_manager: Optional[PermissionManager] = None,
        settings: Optional[VoiceSettings] = None,
    ) -> None:
        self._settings = settings or get_voice_settings()
        self.service_adapter = service_adapter or HunarLinkServiceAdapter(settings=self._settings)
        self.permission_manager = permission_manager or PermissionManager(settings=self._settings)
        self._tools: Dict[str, ToolSpecMetadata] = {}

    def register(self, spec: ToolSpecMetadata) -> None:
        """Register a validated domain tool in the whitelist."""
        if spec.name in self._tools:
            raise ValueError(f"Duplicate tool registration attempted for '{spec.name}'.")
        self._tools[spec.name] = spec

    def register_many(self, specs: Sequence[ToolSpecMetadata]) -> None:
        for spec in specs:
            self.register(spec)

    def get_tool_spec(self, name: str) -> Optional[ToolSpecMetadata]:
        return self._tools.get(name)

    def list_tool_names(self) -> List[str]:
        return list(self._tools.keys())

    def describe_tools(self) -> List[Dict[str, Any]]:
        """Return safe non-secret tool metadata summary for REST inspection."""
        return [
            {
                "name": spec.name,
                "description": spec.description,
                "requires_auth": spec.requires_auth,
                "allowed_roles": list(spec.allowed_roles),
                "ownership_scope": spec.ownership_scope,
                "is_consequential": spec.is_consequential,
            }
            for spec in self._tools.values()
        ]

    def get_tool_definitions(self, *, role: Optional[str] = None) -> List[ToolDefinition]:
        """Export Gemini/LLM ToolDefinitions for registered tools."""
        definitions: List[ToolDefinition] = []
        for spec in self._tools.values():
            raw_schema = spec.args_model.model_json_schema()
            definitions.append(
                ToolDefinition(
                    name=spec.name,
                    description=spec.description,
                    parameters_schema=_clean_json_schema(raw_schema),
                )
            )
        return definitions

    def _finalize_call(
        self,
        *,
        call: ToolCall,
        session_id: str,
        identity: SessionIdentity,
        tool_name: str,
        decision: AuditDecision,
        raw_args: Dict[str, Any],
        started: float,
        result: Dict[str, Any],
        is_error: bool,
        error_code: Optional[str] = None,
    ) -> ToolResultMessage:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        self.permission_manager.record_audit_log(
            session_id=session_id,
            identity=identity,
            tool_name=tool_name,
            decision=decision,
            raw_arguments=raw_args,
            duration_ms=elapsed_ms,
            error_code=error_code,
        )
        return ToolResultMessage(
            call_id=call.call_id,
            name=tool_name,
            result=result,
            is_error=is_error,
        )

    async def execute_tool(
        self,
        call: ToolCall,
        auth_context: Optional[Dict[str, Any]] = None,
    ) -> ToolResultMessage:
        """Authorize, validate, confirm (if consequential), execute, and audit a single tool call."""
        started = time.perf_counter()
        ctx = auth_context or {}
        session_id = str(ctx.get("session_id") or "anonymous_session")
        raw_args = dict(call.arguments or {})

        try:
            identity = self.permission_manager.resolve_identity_from_context(ctx)
        except VoiceAuthError as exc:
            return self._finalize_call(
                call=call,
                session_id=session_id,
                identity=SessionIdentity(session_id=session_id),
                tool_name=call.name,
                decision="denied",
                raw_args=raw_args,
                started=started,
                result={"error": exc.message, "code": exc.code, "requires_auth": True},
                is_error=True,
                error_code=exc.code,
            )

        spec = self._tools.get(call.name)
        if spec is None:
            return self._finalize_call(
                call=call,
                session_id=session_id,
                identity=identity,
                tool_name=call.name,
                decision="denied",
                raw_args=raw_args,
                started=started,
                result={
                    "error": f"Tool '{call.name}' is not registered or permitted.",
                    "code": "unknown_tool",
                },
                is_error=True,
                error_code="unknown_tool",
            )

        try:
            self.permission_manager.authorize_tool_call(identity, spec)
            validated = self.permission_manager.sanitize_and_validate_args(spec, raw_args)
        except ToolPermissionError as exc:
            decision: AuditDecision = (
                "validation_failed"
                if exc.code in ("invalid_arguments", "identity_override_forbidden", "unsafe_input_rejected")
                else "denied"
            )
            return self._finalize_call(
                call=call,
                session_id=session_id,
                identity=identity,
                tool_name=spec.name,
                decision=decision,
                raw_args=raw_args,
                started=started,
                result={"error": exc.message, "code": exc.code, "requires_auth": exc.requires_auth},
                is_error=True,
                error_code=exc.code,
            )

        if spec.is_consequential:
            try:
                summary = (
                    await spec.precheck_and_summarize(validated, identity)
                    if spec.precheck_and_summarize is not None
                    else f"Execute {spec.name}"
                )
            except ToolPermissionError as exc:
                return self._finalize_call(
                    call=call,
                    session_id=session_id,
                    identity=identity,
                    tool_name=spec.name,
                    decision="validation_failed",
                    raw_args=raw_args,
                    started=started,
                    result={"error": exc.message, "code": exc.code},
                    is_error=True,
                    error_code=exc.code,
                )

            confirm_flag = bool(getattr(validated, "confirm", False))
            prompt_payload = self.permission_manager.check_or_request_confirmation(
                session_id=session_id,
                tool_name=spec.name,
                validated_args=validated.model_dump(),
                summary=summary,
                confirm_flag=confirm_flag,
                auth_context=ctx,
            )
            if prompt_payload is not None:
                return self._finalize_call(
                    call=call,
                    session_id=session_id,
                    identity=identity,
                    tool_name=spec.name,
                    decision="confirmation_required",
                    raw_args=raw_args,
                    started=started,
                    result=prompt_payload,
                    is_error=False,
                )

        try:
            result_data = await spec.handler(validated, identity)
        except ToolPermissionError as exc:
            return self._finalize_call(
                call=call,
                session_id=session_id,
                identity=identity,
                tool_name=spec.name,
                decision="denied",
                raw_args=raw_args,
                started=started,
                result={"error": exc.message, "code": exc.code, "requires_auth": exc.requires_auth},
                is_error=True,
                error_code=exc.code,
            )
        except Exception:
            logger.exception("Unhandled error inside HunarLink tool '%s'", spec.name)
            return self._finalize_call(
                call=call,
                session_id=session_id,
                identity=identity,
                tool_name=spec.name,
                decision="failed",
                raw_args=raw_args,
                started=started,
                result={
                    "error": f"Unable to complete '{spec.name}' cleanly right now. Please try again.",
                    "code": "tool_execution_error",
                },
                is_error=True,
                error_code="tool_execution_error",
            )

        arm_info = result_data.pop("_arm_confirmation", None) if isinstance(result_data, dict) else None
        if isinstance(arm_info, dict):
            self.permission_manager.arm_confirmation(
                session_id=session_id,
                tool_name=str(arm_info["tool_name"]),
                validated_args=dict(arm_info["validated_args"]),
                summary=str(arm_info["summary"]),
                turn_seq=int(ctx.get("turn_seq", 0) or 0),
            )
            result_data["requires_confirmation"] = True

        return self._finalize_call(
            call=call,
            session_id=session_id,
            identity=identity,
            tool_name=spec.name,
            decision="allowed",
            raw_args=raw_args,
            started=started,
            result=result_data,
            is_error=False,
        )

    def get_audit_logs(self, *, session_id: Optional[str] = None) -> List[ToolAuditEntry]:
        return self.permission_manager.get_audit_logs(session_id=session_id)


def create_default_tool_registry(
    *,
    service_adapter: Optional[HunarLinkServiceAdapter] = None,
    permission_manager: Optional[PermissionManager] = None,
    settings: Optional[VoiceSettings] = None,
) -> HunarLinkToolRegistry:
    """Instantiate and populate the complete HunarLink Customer, Artisan, Wholesale, and User tool suite."""
    registry = HunarLinkToolRegistry(
        service_adapter=service_adapter,
        permission_manager=permission_manager,
        settings=settings,
    )
    registry.register_many(build_product_tools(registry.service_adapter))
    registry.register_many(build_order_tools(registry.service_adapter, registry.permission_manager))
    registry.register_many(build_seller_tools(registry.service_adapter))
    registry.register_many(build_wholesale_tools(registry.service_adapter))
    registry.register_many(build_user_tools(registry.service_adapter))
    return registry
