"""Secure HunarLink voice tool integration, RBAC, and service adapter package."""

from .permission_manager import (
    PermissionManager,
    SessionIdentity,
    ToolAuditEntry,
    ToolPermissionError,
    ToolSpecMetadata,
    VoiceAuthError,
    create_access_jwt,
    verify_access_jwt,
)
from .service_adapter import HunarLinkServiceAdapter
from .tool_registry import HunarLinkToolRegistry, create_default_tool_registry

__all__ = [
    "HunarLinkServiceAdapter",
    "HunarLinkToolRegistry",
    "PermissionManager",
    "SessionIdentity",
    "ToolAuditEntry",
    "ToolPermissionError",
    "ToolSpecMetadata",
    "VoiceAuthError",
    "create_access_jwt",
    "create_default_tool_registry",
    "verify_access_jwt",
]
