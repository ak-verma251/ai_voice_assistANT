"""Typed exception hierarchy and error-mapping helpers for Sarvam AI integration."""

from __future__ import annotations

import asyncio
import socket
from typing import Optional

import httpx
try:
    from websockets.exceptions import WebSocketException  # type: ignore
except ImportError:  # pragma: no cover
    WebSocketException = ()  # type: ignore[assignment,misc]
from sarvamai.core.api_error import ApiError
from sarvamai.errors import (
    BadGatewayError,
    BadRequestError,
    ContentTooLargeError,
    ForbiddenError,
    GatewayTimeoutError,
    InternalServerError,
    NotFoundError,
    RequestTimeoutError,
    ServiceUnavailableError,
    TooManyRequestsError,
    UnauthorizedError,
    UnprocessableEntityError,
)


def scrub_secret(text: str, secret: Optional[str] = None) -> str:
    """Remove any accidental API key occurrences from error messages before logging."""
    cleaned = text or ""
    if secret and len(secret) >= 6:
        cleaned = cleaned.replace(secret, "[REDACTED]")
    return cleaned


class SarvamError(Exception):
    """Base exception for all Sarvam AI integration errors."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        error_code: Optional[str] = None,
        is_retryable: bool = False,
        cause: Optional[BaseException] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code or "sarvam_error"
        self.is_retryable = is_retryable
        if cause is not None:
            self.__cause__ = cause


class SarvamConfigurationError(SarvamError):
    """Raised when SARVAM_API_KEY or configuration parameters are missing/invalid."""

    def __init__(self, message: str) -> None:
        super().__init__(message, error_code="sarvam_config_error", is_retryable=False)


class SarvamAuthenticationError(SarvamError):
    """Raised on 401/403 authentication or authorization failures."""

    def __init__(
        self, message: str, *, status_code: int = 401, cause: Optional[BaseException] = None
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_code="sarvam_auth_error",
            is_retryable=False,
            cause=cause,
        )


class SarvamRateLimitError(SarvamError):
    """Raised on HTTP 429 or WebSocket quota/rate-limit rejections."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 429,
        retry_after_sec: Optional[float] = None,
        cause: Optional[BaseException] = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_code="sarvam_rate_limit",
            is_retryable=True,
            cause=cause,
        )
        self.retry_after_sec = retry_after_sec


class SarvamTimeoutError(SarvamError):
    """Raised when a Sarvam REST or WebSocket operation times out."""

    def __init__(self, message: str, *, cause: Optional[BaseException] = None) -> None:
        super().__init__(
            message,
            status_code=408,
            error_code="sarvam_timeout",
            is_retryable=True,
            cause=cause,
        )


class SarvamNetworkError(SarvamError):
    """Raised on transient TCP/DNS/TLS connection failures."""

    def __init__(self, message: str, *, cause: Optional[BaseException] = None) -> None:
        super().__init__(
            message,
            error_code="sarvam_network_error",
            is_retryable=True,
            cause=cause,
        )


class SarvamBadRequestError(SarvamError):
    """Raised on invalid audio codecs, parameter bounds, or 4xx request rejections."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 400,
        error_code: str = "sarvam_bad_request",
        cause: Optional[BaseException] = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_code=error_code,
            is_retryable=False,
            cause=cause,
        )


class SarvamUnsupportedLanguageError(SarvamBadRequestError):
    """Raised when a requested language is unsupported by the target Sarvam model."""

    def __init__(self, language_code: str, model_name: str) -> None:
        super().__init__(
            f"Language '{language_code}' is not supported by Sarvam model '{model_name}'.",
            status_code=400,
            error_code="sarvam_unsupported_language",
        )
        self.language_code = language_code
        self.model_name = model_name


class SarvamServiceUnavailableError(SarvamError):
    """Raised on Sarvam 5xx upstream outages."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 503,
        cause: Optional[BaseException] = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_code="sarvam_service_unavailable",
            is_retryable=True,
            cause=cause,
        )


class SarvamStreamError(SarvamError):
    """Raised on WebSocket streaming protocol errors."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        error_code: str = "sarvam_stream_error",
        is_retryable: bool = True,
        cause: Optional[BaseException] = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_code=error_code,
            is_retryable=is_retryable,
            cause=cause,
        )


def map_sarvam_exception(
    exc: BaseException,
    *,
    secret: Optional[str] = None,
) -> SarvamError:
    """Convert raw Sarvam SDK, httpx, or asyncio exceptions into typed SarvamError."""
    if isinstance(exc, SarvamError):
        return exc

    raw_msg = scrub_secret(str(exc), secret)

    if isinstance(exc, (asyncio.TimeoutError, httpx.TimeoutException, RequestTimeoutError, GatewayTimeoutError)):
        return SarvamTimeoutError(f"Sarvam API request timed out: {raw_msg}", cause=exc)

    if isinstance(exc, httpx.ConnectError):
        return SarvamNetworkError(f"Failed to connect to Sarvam API: {raw_msg}", cause=exc)

    if isinstance(exc, httpx.RequestError):
        return SarvamNetworkError(f"Network error communicating with Sarvam API: {raw_msg}", cause=exc)

    if isinstance(exc, (socket.gaierror, OSError)):
        return SarvamNetworkError(f"Failed to connect to Sarvam API: {raw_msg}", cause=exc)

    if WebSocketException and isinstance(exc, WebSocketException):
        return SarvamNetworkError(f"WebSocket connection error communicating with Sarvam API: {raw_msg}", cause=exc)

    if isinstance(exc, (UnauthorizedError, ForbiddenError)):
        status = getattr(exc, "status_code", 401) or 401
        return SarvamAuthenticationError(
            "Sarvam API authentication failed. Verify SARVAM_API_KEY.",
            status_code=status,
            cause=exc,
        )

    if isinstance(exc, TooManyRequestsError):
        return SarvamRateLimitError(
            f"Sarvam API rate limit exceeded: {raw_msg}",
            status_code=429,
            cause=exc,
        )

    if isinstance(exc, (BadRequestError, UnprocessableEntityError, ContentTooLargeError, NotFoundError)):
        status = getattr(exc, "status_code", 400) or 400
        return SarvamBadRequestError(
            f"Sarvam API rejected request ({status}): {raw_msg}",
            status_code=status,
            cause=exc,
        )

    if isinstance(exc, (InternalServerError, BadGatewayError, ServiceUnavailableError)):
        status = getattr(exc, "status_code", 503) or 503
        return SarvamServiceUnavailableError(
            f"Sarvam API upstream unavailable ({status}): {raw_msg}",
            status_code=status,
            cause=exc,
        )

    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status in (401, 403):
            return SarvamAuthenticationError(
                "Sarvam API authentication failed. Verify SARVAM_API_KEY.",
                status_code=status,
                cause=exc,
            )
        if status == 429:
            retry_after = exc.response.headers.get("retry-after")
            retry_sec = float(retry_after) if retry_after and retry_after.isdigit() else None
            return SarvamRateLimitError(
                f"Sarvam API rate limit exceeded: {raw_msg}",
                status_code=status,
                retry_after_sec=retry_sec,
                cause=exc,
            )
        if status in (408, 504):
            return SarvamTimeoutError(f"Sarvam API timed out ({status}): {raw_msg}", cause=exc)
        if status >= 500:
            return SarvamServiceUnavailableError(
                f"Sarvam API server error ({status}): {raw_msg}",
                status_code=status,
                cause=exc,
            )
        return SarvamBadRequestError(
            f"Sarvam API client error ({status}): {raw_msg}",
            status_code=status,
            cause=exc,
        )

    if isinstance(exc, ApiError):
        status = getattr(exc, "status_code", None)
        if status in (401, 403):
            return SarvamAuthenticationError(
                "Sarvam API authentication failed. Verify SARVAM_API_KEY.",
                status_code=status,
                cause=exc,
            )
        if status == 429:
            return SarvamRateLimitError(f"Sarvam rate limit: {raw_msg}", status_code=429, cause=exc)
        if status and status >= 500:
            return SarvamServiceUnavailableError(
                f"Sarvam API upstream error ({status}): {raw_msg}",
                status_code=status,
                cause=exc,
            )
        if status and 400 <= status < 500:
            return SarvamBadRequestError(
                f"Sarvam API request error ({status}): {raw_msg}",
                status_code=status,
                cause=exc,
            )
        return SarvamNetworkError(f"Sarvam SDK API error: {raw_msg}", cause=exc)

    return SarvamError(f"Unexpected Sarvam provider error: {raw_msg}", cause=exc)
