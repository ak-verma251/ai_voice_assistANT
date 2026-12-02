"""Authentication, RBAC authorization, input validation, confirmation gate, and audit logging."""

from __future__ import annotations

import base64
from collections import deque
from dataclasses import dataclass
import hashlib
import hmac
import json
import logging
import re
import threading
import time
from typing import Any, Awaitable, Callable, Deque, Dict, Iterable, Literal, Optional, Sequence, Tuple, Type

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..config import VoiceSettings, get_voice_settings

audit_logger = logging.getLogger("hunarlink.voice.tools.audit")
security_logger = logging.getLogger("hunarlink.voice.tools.security")

UserRole = Literal["GUEST", "CUSTOMER", "SELLER", "WHOLESALE_BUYER", "ADMIN"]
OwnershipScope = Literal["public", "authenticated_user", "buyer_order", "seller_self"]

# Reserved identity keys that LLMs or untrusted callers must NEVER inject via tool arguments.
SPOOFED_IDENTITY_FIELDS = frozenset(
    {
        "user_id",
        "caller_id",
        "buyer_user_id",
        "owner_id",
        "seller_id",
        "artisan_id",
        "role",
        "roles",
        "auth_token",
        "access_token",
        "is_admin",
        "authenticated",
    }
)

# Sensitive keys redacted from structured audit logs.
_REDACTED_AUDIT_KEYS = frozenset(
    {"auth_token", "access_token", "refresh_token", "password", "secret", "api_key", "phone", "email"}
)

_SQL_INJECTION_PATTERNS = (
    re.compile(r";\s*(?:drop|alter|truncate|delete|insert|update|create|exec)\b", re.IGNORECASE),
    re.compile(r"\bunion\s+(?:all\s+)?select\b", re.IGNORECASE),
    re.compile(r"\bselect\b.{1,80}\bfrom\b", re.IGNORECASE),
    re.compile(r"/\*.*\*/", re.DOTALL),
    re.compile(r"\bxp_cmdshell\b", re.IGNORECASE),
    re.compile(r"['\"]\s*or\s*['\"]?\d+['\"]?\s*=\s*['\"]?\d+", re.IGNORECASE),
)

_NEGATION_CONFIRM_RE = re.compile(
    r"(?<!\w)(?:no|not|don't|dont|do\s+not|never|cancel|stop|abort|wait|nahi|mat|ना|नहीं|मत|نہیں)(?!\w)",
    re.IGNORECASE,
)
_AFFIRMATIVE_CONFIRM_RE = re.compile(
    r"(?<!\w)(?:yes|yeah|yep|confirm|confirmed|proceed|submit|approve|ok|okay|sure|"
    r"go\s+ahead|please\s+do|haan|ha|ji|bilkul|bhej\s+do|bhej\s+dijiye|"
    r"हाँ|जी|ठीक\s*है|कर\s*दीजिए|भेज\s*दीजिए|ਠੀਕ|ਹਾਂ|ਜੀ\s*ਹਾਂ|جی\s*ہاں|ہاں)(?!\w)",
    re.IGNORECASE,
)


class VoiceAuthError(PermissionError):
    """Raised when presented authentication credentials are invalid or expired."""

    def __init__(self, message: str, *, code: str = "authentication_failed") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


class ToolPermissionError(PermissionError):
    """Raised when a caller fails RBAC, ownership, or validation checks."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "permission_denied",
        requires_auth: bool = False,
        required_roles: Sequence[str] = (),
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.requires_auth = requires_auth
        self.required_roles = tuple(required_roles)


class SessionIdentity(BaseModel):
    """Immutable server-authoritative caller identity bound to a voice session."""

    model_config = ConfigDict(frozen=True)

    authenticated: bool = False
    user_id: Optional[str] = None
    email: Optional[str] = None
    display_name: Optional[str] = None
    role: str = "GUEST"
    roles: Tuple[str, ...] = ("GUEST",)
    seller_id: Optional[str] = None
    session_id: Optional[str] = None

    def has_any_role(self, allowed_roles: Iterable[str]) -> bool:
        allowed = {r.upper() for r in allowed_roles}
        caller_roles = {r.upper() for r in self.roles} | {self.role.upper()}
        return bool(allowed & caller_roles)


@dataclass(frozen=True)
class ToolSpecMetadata:
    """Security and schema descriptor for a registered HunarLink voice tool."""

    name: str
    description: str
    args_model: Type[BaseModel]
    allowed_roles: Tuple[str, ...]
    handler: Callable[[BaseModel, SessionIdentity], Awaitable[Dict[str, Any]]]
    requires_auth: bool = False
    ownership_scope: OwnershipScope = "public"
    is_consequential: bool = False
    precheck_and_summarize: Optional[
        Callable[[BaseModel, SessionIdentity], Awaitable[str]]
    ] = None


class _PendingConfirmation(BaseModel):
    tool_name: str
    payload_hash: str
    proposed_turn_seq: int
    summary: str
    expires_at: float


class ToolAuditEntry(BaseModel):
    """Sanitized structured audit record written for every tool invocation."""

    timestamp: float
    session_id: str
    user_id: Optional[str] = None
    role: str
    tool_name: str
    decision: Literal[
        "allowed",
        "denied",
        "confirmation_required",
        "validation_failed",
        "failed",
    ]
    duration_ms: int = 0
    sanitized_args: Dict[str, Any] = Field(default_factory=dict)
    error_code: Optional[str] = None


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def create_access_jwt(
    claims: Dict[str, Any],
    *,
    secret: str,
    expires_in_sec: int = 3600,
    now_ts: Optional[int] = None,
) -> str:
    """Create a standard RFC 7519 HS256 JWT token cleanly with stdlib HMAC."""
    if not secret:
        raise ValueError("JWT secret key must not be empty.")
    now = int(time.time() if now_ts is None else now_ts)
    header = {"alg": "HS256", "typ": "JWT"}
    payload = dict(claims)
    payload.setdefault("iat", now)
    payload.setdefault("exp", now + max(1, expires_in_sec))

    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    payload_b64 = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def verify_access_jwt(token: str, *, secret: str, now_ts: Optional[int] = None) -> Dict[str, Any]:
    """Cryptographically verify an HS256 JWT signature and expiration claim."""
    if not token or not secret:
        raise VoiceAuthError("Missing authentication token or verification key.")
    parts = token.strip().split(".")
    if len(parts) != 3:
        raise VoiceAuthError("Malformed JWT token format.")

    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        signature = _b64url_decode(sig_b64)
    except Exception as exc:
        raise VoiceAuthError("Corrupted JWT payload or encoding.") from exc

    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise VoiceAuthError("Unsupported JWT signing algorithm.")
    if not isinstance(payload, dict):
        raise VoiceAuthError("JWT claims must decode to an object.")

    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    if not hmac.compare_digest(signature, expected_sig):
        raise VoiceAuthError("JWT signature verification failed.")

    now = int(time.time() if now_ts is None else now_ts)
    exp = payload.get("exp")
    if exp is None or not isinstance(exp, (int, float)) or int(exp) <= now:
        raise VoiceAuthError("Authentication token has expired.")

    nbf = payload.get("nbf")
    if nbf is not None and isinstance(nbf, (int, float)) and int(nbf) > now + 5:
        raise VoiceAuthError("Authentication token is not active yet.")

    return payload


def _sanitize_for_audit(value: Any) -> Any:
    if isinstance(value, dict):
        sanitized: Dict[str, Any] = {}
        for k, v in value.items():
            key_lower = str(k).lower()
            if key_lower in _REDACTED_AUDIT_KEYS or "token" in key_lower or "secret" in key_lower:
                sanitized[str(k)] = "[REDACTED]"
            else:
                sanitized[str(k)] = _sanitize_for_audit(v)
        return sanitized
    if isinstance(value, list):
        return [_sanitize_for_audit(item) for item in value[:10]]
    if isinstance(value, str):
        return value[:160]
    return value


def _assert_no_sql_injection(value: Any, *, field_path: str = "input") -> None:
    if isinstance(value, str):
        for pattern in _SQL_INJECTION_PATTERNS:
            if pattern.search(value):
                raise ToolPermissionError(
                    f"Rejected unsafe syntax in argument '{field_path}'. Arbitrary SQL or script control syntax is forbidden.",
                    code="unsafe_input_rejected",
                )
    elif isinstance(value, dict):
        for k, v in value.items():
            _assert_no_sql_injection(v, field_path=f"{field_path}.{k}")
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            _assert_no_sql_injection(item, field_path=f"{field_path}[{idx}]")


class PermissionManager:
    """Enforces authentication, RBAC, ownership checks, confirmation gates, and auditing."""

    def __init__(self, settings: Optional[VoiceSettings] = None) -> None:
        self._settings = settings or get_voice_settings()
        self._lock = threading.Lock()
        self._pending_confirmations: Dict[str, _PendingConfirmation] = {}
        self._audit_log: Deque[ToolAuditEntry] = deque(maxlen=500)
        self._dev_demo_tokens: Dict[str, SessionIdentity] = {
            "hl_demo_customer_token": SessionIdentity(
                authenticated=True,
                user_id="user_1",
                email="priya.sharma@valleycollector.in",
                display_name="Priya Sharma",
                role="CUSTOMER",
                roles=("CUSTOMER",),
            ),
            "hl_demo_seller_token": SessionIdentity(
                authenticated=True,
                user_id="seller_user_1",
                email="wani.atelier@hunarlink.in",
                display_name="Ghulam Mohammad Wani",
                role="SELLER",
                roles=("SELLER",),
                seller_id="seller_1",
            ),
        }

    def issue_jwt(
        self,
        *,
        user_id: str,
        roles: Sequence[str] = ("CUSTOMER",),
        seller_id: Optional[str] = None,
        display_name: Optional[str] = None,
        email: Optional[str] = None,
        expires_in_sec: Optional[int] = None,
    ) -> str:
        """Issue a signed HS256 JWT token for local gateway clients and tests."""
        secret = self._settings.get_jwt_secret_key()
        if not secret:
            raise VoiceAuthError("JWT_SECRET_KEY must be configured in production.")
        norm_roles = [str(r).strip().upper() for r in roles if str(r).strip()] or ["CUSTOMER"]
        claims: Dict[str, Any] = {
            "sub": user_id,
            "user_id": user_id,
            "roles": norm_roles,
            "role": norm_roles[0],
        }
        if seller_id:
            claims["seller_id"] = seller_id
        if display_name:
            claims["name"] = display_name
        if email:
            claims["email"] = email
        return create_access_jwt(
            claims,
            secret=secret,
            expires_in_sec=expires_in_sec or self._settings.jwt_ttl_sec,
        )

    def authenticate_token(
        self,
        token: Optional[str],
        *,
        session_id: Optional[str] = None,
    ) -> SessionIdentity:
        """Validate Bearer JWT or return immutable GUEST identity when omitted."""
        cleaned = (token or "").strip()
        if cleaned.lower().startswith("bearer "):
            cleaned = cleaned[7:].strip()

        if not cleaned:
            return SessionIdentity(
                authenticated=False,
                user_id=None,
                role="GUEST",
                roles=("GUEST",),
                session_id=session_id,
            )

        if (
            self._settings.environment != "production"
            and self._settings.voice_allow_dev_demo_auth
            and cleaned in self._dev_demo_tokens
        ):
            base = self._dev_demo_tokens[cleaned]
            return base.model_copy(update={"session_id": session_id})

        secret = self._settings.get_jwt_secret_key()
        if not secret:
            raise VoiceAuthError(
                "Authentication could not be verified: JWT_SECRET_KEY is not configured."
            )

        claims = verify_access_jwt(cleaned, secret=secret)
        raw_user_id = claims.get("user_id") or claims.get("sub")
        if not raw_user_id or not str(raw_user_id).strip():
            raise VoiceAuthError("Authentication token is missing required user identifier claim.")

        raw_roles = claims.get("roles")
        if isinstance(raw_roles, list) and raw_roles:
            roles_tuple = tuple(str(r).strip().upper() for r in raw_roles if str(r).strip())
        elif claims.get("role"):
            roles_tuple = (str(claims["role"]).strip().upper(),)
        else:
            roles_tuple = ("CUSTOMER",)

        primary_role = roles_tuple[0]
        seller_id = claims.get("seller_id")
        return SessionIdentity(
            authenticated=True,
            user_id=str(raw_user_id).strip(),
            email=str(claims["email"]) if claims.get("email") else None,
            display_name=str(claims["name"]) if claims.get("name") else None,
            role=primary_role,
            roles=roles_tuple,
            seller_id=str(seller_id).strip() if seller_id else None,
            session_id=session_id,
        )

    def resolve_identity_from_context(
        self,
        auth_context: Optional[Dict[str, Any]],
    ) -> SessionIdentity:
        """Build authoritative SessionIdentity strictly from server auth context (never LLM args)."""
        ctx = auth_context or {}
        if ctx.get("auth_token"):
            return self.authenticate_token(
                str(ctx["auth_token"]),
                session_id=str(ctx.get("session_id")) if ctx.get("session_id") else None,
            )

        raw_identity = ctx.get("identity")
        if isinstance(raw_identity, SessionIdentity):
            return raw_identity
        if isinstance(raw_identity, dict):
            return SessionIdentity.model_validate(raw_identity)

        session_id = str(ctx["session_id"]) if ctx.get("session_id") else None
        raw_user_id = ctx.get("user_id")
        authenticated = bool(ctx.get("authenticated", bool(raw_user_id)))
        if not authenticated or not raw_user_id:
            return SessionIdentity(
                authenticated=False,
                user_id=None,
                role="GUEST",
                roles=("GUEST",),
                session_id=session_id,
            )

        raw_roles = ctx.get("roles")
        if isinstance(raw_roles, (list, tuple)) and raw_roles:
            roles_tuple = tuple(str(r).strip().upper() for r in raw_roles if str(r).strip())
        else:
            roles_tuple = (str(ctx.get("user_role") or "CUSTOMER").strip().upper(),)

        return SessionIdentity(
            authenticated=True,
            user_id=str(raw_user_id).strip(),
            email=str(ctx["email"]) if ctx.get("email") else None,
            display_name=str(ctx["user_name"]) if ctx.get("user_name") else None,
            role=roles_tuple[0],
            roles=roles_tuple,
            seller_id=str(ctx["seller_id"]).strip() if ctx.get("seller_id") else None,
            session_id=session_id,
        )

    def authorize_tool_call(self, identity: SessionIdentity, spec: ToolSpecMetadata) -> None:
        """Enforce authentication, role membership, and seller binding."""
        if spec.requires_auth and (not identity.authenticated or not identity.user_id):
            raise ToolPermissionError(
                "Please sign in first to access this feature.",
                code="authentication_required",
                requires_auth=True,
                required_roles=spec.allowed_roles,
            )

        if not identity.has_any_role(spec.allowed_roles):
            raise ToolPermissionError(
                f"Your account role ({identity.role}) is not permitted to perform this action.",
                code="insufficient_role",
                requires_auth=not identity.authenticated,
                required_roles=spec.allowed_roles,
            )

        if spec.ownership_scope == "seller_self" and not identity.has_any_role(("ADMIN",)):
            if not identity.seller_id:
                raise ToolPermissionError(
                    "This action requires a verified seller profile bound to your account.",
                    code="seller_profile_required",
                    requires_auth=True,
                    required_roles=("SELLER",),
                )

    def sanitize_and_validate_args(
        self,
        spec: ToolSpecMetadata,
        raw_arguments: Any,
    ) -> BaseModel:
        """Reject identity overrides, validate types with Pydantic, and block SQL-control inputs."""
        if raw_arguments is None:
            raw_dict: Dict[str, Any] = {}
        elif isinstance(raw_arguments, dict):
            raw_dict = dict(raw_arguments)
        else:
            raise ToolPermissionError(
                "Tool arguments must be a JSON object.",
                code="invalid_arguments",
            )

        spoofed_keys = sorted(k for k in raw_dict.keys() if str(k).lower() in SPOOFED_IDENTITY_FIELDS)
        if spoofed_keys:
            security_logger.warning(
                "Blocked spoofed identity field(s) %s passed to tool '%s'",
                spoofed_keys,
                spec.name,
            )
            raise ToolPermissionError(
                "Caller identity, role, or seller ID cannot be supplied in tool arguments; your verified session identity is enforced automatically.",
                code="identity_override_forbidden",
            )

        _assert_no_sql_injection(raw_dict, field_path=spec.name)

        try:
            return spec.args_model.model_validate(raw_dict)
        except ValidationError as exc:
            first_err = exc.errors()[0] if exc.errors() else {}
            loc = ".".join(str(p) for p in first_err.get("loc", ()))
            msg = first_err.get("msg", "Invalid tool argument.")
            raise ToolPermissionError(
                f"Invalid argument '{loc}': {msg}" if loc else f"Invalid tool arguments: {msg}",
                code="invalid_arguments",
            ) from exc

    @staticmethod
    def check_order_ownership(identity: SessionIdentity, order: Dict[str, Any]) -> None:
        """Verify caller owns the requested order unless caller holds ADMIN role."""
        if identity.has_any_role(("ADMIN",)):
            return
        owner_id = str(order.get("buyer_user_id") or "").strip()
        if not identity.user_id or owner_id != identity.user_id:
            raise ToolPermissionError(
                "You do not have permission to view that order. Orders belong strictly to the purchasing account.",
                code="order_ownership_denied",
            )

    def _build_payload_hash(self, tool_name: str, payload: Dict[str, Any]) -> str:
        normalized: Dict[str, Any] = {}
        for k, v in payload.items():
            if k in ("confirm", "notes"):
                continue
            if isinstance(v, str):
                normalized[k] = re.sub(r"\s+", " ", v.strip().lower())
            else:
                normalized[k] = v
        blob = json.dumps({"tool": tool_name, "args": normalized}, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]

    def arm_confirmation(
        self,
        *,
        session_id: str,
        tool_name: str,
        validated_args: Dict[str, Any],
        summary: str,
        turn_seq: int,
    ) -> None:
        """Pre-arm server-side confirmation from a validated draft in turn `turn_seq`."""
        payload_hash = self._build_payload_hash(tool_name, validated_args)
        now = time.monotonic()
        with self._lock:
            self._pending_confirmations[session_id] = _PendingConfirmation(
                tool_name=tool_name,
                payload_hash=payload_hash,
                proposed_turn_seq=int(turn_seq),
                summary=summary,
                expires_at=now + self._settings.tool_confirmation_ttl_sec,
            )

    def check_or_request_confirmation(
        self,
        *,
        session_id: str,
        tool_name: str,
        validated_args: Dict[str, Any],
        summary: str,
        confirm_flag: bool = False,
        auth_context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Two-step server-enforced confirmation for consequential tools.

        Prevents LLM self-confirmation within the same conversational turn: the action must first
        be proposed in turn T (`requires_confirmation=True`) and only executes in turn >= T+1 when
        the user explicitly confirms (via voice affirmative or UI `user_confirmed_action` token).
        """
        ctx = auth_context or {}
        turn_seq = int(ctx.get("turn_seq", 0) or 0)
        user_text = str(ctx.get("user_text") or "")
        ui_confirmed = bool(ctx.get("user_confirmed_action"))
        payload_hash = self._build_payload_hash(tool_name, validated_args)
        now = time.monotonic()

        with self._lock:
            pending = self._pending_confirmations.get(session_id)
            if pending is not None and pending.expires_at < now:
                self._pending_confirmations.pop(session_id, None)
                pending = None

            user_affirmed = ui_confirmed or (
                bool(_AFFIRMATIVE_CONFIRM_RE.search(user_text))
                and not bool(_NEGATION_CONFIRM_RE.search(user_text))
            )

            can_execute = (
                pending is not None
                and pending.tool_name == tool_name
                and pending.payload_hash == payload_hash
                and (
                    ui_confirmed
                    or (turn_seq > pending.proposed_turn_seq and user_affirmed)
                )
            )
            if can_execute:
                self._pending_confirmations.pop(session_id, None)
                return None

            self._pending_confirmations[session_id] = _PendingConfirmation(
                tool_name=tool_name,
                payload_hash=payload_hash,
                proposed_turn_seq=turn_seq,
                summary=summary,
                expires_at=now + self._settings.tool_confirmation_ttl_sec,
            )

        return {
            "status": "confirmation_required",
            "requires_confirmation": True,
            "action": tool_name,
            "summary": summary,
            "message": (
                "Explicit user confirmation is required before submitting this action. "
                f"Summarize the details ({summary}) clearly and ask the user to confirm before calling again."
            ),
        }

    def record_audit_log(
        self,
        *,
        session_id: str,
        identity: SessionIdentity,
        tool_name: str,
        decision: Literal[
            "allowed",
            "denied",
            "confirmation_required",
            "validation_failed",
            "failed",
        ],
        raw_arguments: Dict[str, Any],
        duration_ms: int = 0,
        error_code: Optional[str] = None,
    ) -> ToolAuditEntry:
        entry = ToolAuditEntry(
            timestamp=time.time(),
            session_id=session_id,
            user_id=identity.user_id,
            role=identity.role,
            tool_name=tool_name,
            decision=decision,
            duration_ms=max(0, int(duration_ms)),
            sanitized_args=_sanitize_for_audit(raw_arguments),
            error_code=error_code,
        )
        with self._lock:
            self._audit_log.append(entry)

        log_fn = audit_logger.info if decision in ("allowed", "confirmation_required") else audit_logger.warning
        log_fn(
            "tool=%s decision=%s session=%s user=%s role=%s error=%s duration_ms=%d args=%s",
            tool_name,
            decision,
            session_id,
            identity.user_id or "anonymous",
            identity.role,
            error_code or "none",
            entry.duration_ms,
            json.dumps(entry.sanitized_args, ensure_ascii=False),
        )
        return entry

    def get_audit_logs(self, *, session_id: Optional[str] = None) -> list[ToolAuditEntry]:
        with self._lock:
            items = list(self._audit_log)
        if session_id:
            return [e for e in items if e.session_id == session_id]
        return items

    def clear_session(self, session_id: str) -> None:
        with self._lock:
            self._pending_confirmations.pop(session_id, None)
