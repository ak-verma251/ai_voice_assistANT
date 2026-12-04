"""Reusable Sarvam AI SDK and HTTP client lifecycle manager."""

from __future__ import annotations

import asyncio
from contextlib import AbstractAsyncContextManager, asynccontextmanager
import logging
import socket
from typing import Any, AsyncIterator, Awaitable, Callable, Optional, Type, TypeVar
import urllib.parse

import httpx
from sarvamai import AsyncSarvamAI
from sarvamai.core.api_error import ApiError
from sarvamai.core.jsonable_encoder import jsonable_encoder
from sarvamai.core.query_encoder import encode_query
from sarvamai.core.remove_none_from_dict import remove_none_from_dict
from sarvamai.core.websocket_compat import InvalidWebSocketStatus, get_status_code
from sarvamai.environment import SarvamAIEnvironment

try:
    from websockets.legacy.client import connect as websockets_client_connect  # type: ignore
except ImportError:  # pragma: no cover
    from websockets import connect as websockets_client_connect  # type: ignore

from ...config import VoiceSettings, get_voice_settings
from .exceptions import (
    SarvamConfigurationError,
    SarvamError,
    SarvamNetworkError,
    SarvamRateLimitError,
    map_sarvam_exception,
)

logger = logging.getLogger(__name__)
T = TypeVar("T")
TSocket = TypeVar("TSocket")


class SarvamClientManager:
    """Maintains reusable async Sarvam SDK and httpx streaming clients with retry support."""

    def __init__(self, settings: Optional[VoiceSettings] = None) -> None:
        self._settings = settings or get_voice_settings()
        self._sdk_client: Optional[AsyncSarvamAI] = None
        self._httpx_client: Optional[httpx.AsyncClient] = None
        self._prefer_ipv4_runtime: bool = self._settings.sarvam_prefer_ipv4
        self._lock = asyncio.Lock()

    @property
    def settings(self) -> VoiceSettings:
        return self._settings

    def _require_api_key(self) -> str:
        key = self._settings.get_sarvam_api_key()
        if not key or key.upper() in {"SARVAM_API_KEY", "YOUR_API_KEY", "YOUR_API_SUBSCRIPTION_KEY"}:
            raise SarvamConfigurationError(
                "SARVAM_API_KEY is missing or unset. Configure it in backend `.env`."
            )
        return key

    def _build_environment(self) -> SarvamAIEnvironment:
        return SarvamAIEnvironment(
            base=self._settings.sarvam_rest_base_url.rstrip("/"),
            creative=f"{self._settings.sarvam_rest_base_url.rstrip('/')}/dubbing",
            production=self._settings.sarvam_ws_base_url.rstrip("/"),
        )

    async def get_httpx_client(self) -> httpx.AsyncClient:
        """Return a warm pooled httpx.AsyncClient for streaming proxy calls."""
        async with self._lock:
            if self._httpx_client is None or self._httpx_client.is_closed:
                timeout = httpx.Timeout(
                    connect=self._settings.sarvam_stream_connect_timeout_sec,
                    read=self._settings.sarvam_rest_timeout_sec,
                    write=self._settings.sarvam_rest_timeout_sec,
                    pool=self._settings.sarvam_stream_connect_timeout_sec,
                )
                limits = httpx.Limits(max_connections=50, max_keepalive_connections=20)
                transport = (
                    httpx.AsyncHTTPTransport(local_address="0.0.0.0", limits=limits)
                    if self._prefer_ipv4_runtime
                    else httpx.AsyncHTTPTransport(limits=limits)
                )
                self._httpx_client = httpx.AsyncClient(
                    timeout=timeout,
                    limits=limits,
                    transport=transport,
                )
            return self._httpx_client

    async def reset_network_clients(self, *, disable_ipv4_pin: bool = False) -> None:
        """Close stale pooled clients and optionally drop IPv4 pinning for dual-stack/NAT64 networks."""
        async with self._lock:
            if disable_ipv4_pin:
                self._prefer_ipv4_runtime = False
            if self._httpx_client is not None and not self._httpx_client.is_closed:
                await self._httpx_client.aclose()
            self._httpx_client = None
            self._sdk_client = None

    async def prepare_retry_delay(self, mapped: SarvamError, attempt: int) -> float:
        """Reset stale/IPv4-locked sockets on network errors and return capped retry backoff seconds."""
        if isinstance(mapped, SarvamNetworkError):
            await self.reset_network_clients(disable_ipv4_pin=True)
        if isinstance(mapped, SarvamRateLimitError) and mapped.retry_after_sec is not None:
            return min(mapped.retry_after_sec, 10.0)
        return min(self._settings.sarvam_retry_base_delay_sec * (2**attempt), 10.0)

    async def get_sdk_client(self) -> AsyncSarvamAI:
        """Return a reusable AsyncSarvamAI client bound to configured timeouts and key."""
        api_key = self._require_api_key()
        http_client = await self.get_httpx_client()
        async with self._lock:
            if self._sdk_client is None:
                self._sdk_client = AsyncSarvamAI(
                    environment=self._build_environment(),
                    api_subscription_key=api_key,
                    httpx_client=http_client,
                    timeout=self._settings.sarvam_rest_timeout_sec,
                )
            return self._sdk_client

    def get_auth_headers(self) -> dict[str, str]:
        """Return authentication headers required by Sarvam REST/streaming endpoints."""
        api_key = self._require_api_key()
        return {"api-subscription-key": api_key}

    @asynccontextmanager
    async def open_sdk_websocket(
        self,
        *,
        sdk: Any,
        path: str,
        params: dict[str, Any],
        socket_cls: Type[TSocket],
        fallback_connect: Callable[..., AbstractAsyncContextManager[TSocket]],
    ) -> AsyncIterator[TSocket]:
        """Open a Sarvam WebSocket with IPv4 preference and automatic dual-stack fallback on DNS/socket errors."""
        if not isinstance(sdk, AsyncSarvamAI):
            async with fallback_connect(**params) as ws:
                yield ws
            return

        ws_url = self._build_environment().production.rstrip("/") + path
        encoded_params = encode_query(jsonable_encoder(remove_none_from_dict(params)))
        if encoded_params:
            ws_url = f"{ws_url}?{urllib.parse.urlencode(encoded_params)}"
        headers = sdk._client_wrapper.get_headers()
        families = (socket.AF_INET, socket.AF_UNSPEC) if self._prefer_ipv4_runtime else (socket.AF_UNSPEC,)

        last_os_exc: Optional[BaseException] = None
        for idx, fam in enumerate(families):
            try:
                async with websockets_client_connect(
                    ws_url,
                    extra_headers=headers,
                    family=fam,
                    open_timeout=self._settings.sarvam_stream_connect_timeout_sec,
                ) as protocol:
                    yield socket_cls(websocket=protocol)  # type: ignore[call-arg]
                return
            except InvalidWebSocketStatus as exc:
                status_code = get_status_code(exc)
                body = (
                    "Websocket initialized with invalid credentials."
                    if status_code == 401
                    else "Unexpected error when initializing websocket connection."
                )
                raise ApiError(status_code=status_code, headers=dict(headers), body=body) from exc
            except (OSError, asyncio.TimeoutError) as exc:
                last_os_exc = exc
                if idx == 0 and len(families) > 1:
                    logger.info(
                        "Sarvam WS IPv4 connect failed (%s); falling back to dual-stack AF_UNSPEC.",
                        exc,
                    )
                    self._prefer_ipv4_runtime = False
                    continue
                raise

        if last_os_exc is not None:  # pragma: no cover
            raise last_os_exc

    async def execute_with_retry(
        self,
        operation_name: str,
        coro_factory: Callable[[], Awaitable[T]],
        *,
        max_retries: Optional[int] = None,
    ) -> T:
        """Execute an async Sarvam SDK operation with bounded exponential backoff."""
        retries = self._settings.sarvam_max_retries if max_retries is None else max_retries
        base_delay = self._settings.sarvam_retry_base_delay_sec
        secret = self._settings.get_sarvam_api_key()

        for attempt in range(retries + 1):
            try:
                return await coro_factory()
            except (GeneratorExit, asyncio.CancelledError):
                raise
            except Exception as exc:
                mapped: SarvamError = map_sarvam_exception(exc, secret=secret)
                if not mapped.is_retryable or attempt >= retries:
                    logger.warning(
                        "Sarvam operation '%s' failed (attempt %d/%d, retryable=%s): %s",
                        operation_name,
                        attempt + 1,
                        retries + 1,
                        mapped.is_retryable,
                        mapped.message,
                    )
                    if mapped is exc:
                        raise
                    raise mapped from exc

                delay = await self.prepare_retry_delay(mapped, attempt)
                logger.info(
                    "Retrying Sarvam operation '%s' in %.2fs (attempt %d/%d)",
                    operation_name,
                    delay,
                    attempt + 1,
                    retries + 1,
                )
                await asyncio.sleep(delay)

        raise SarvamError(f"Sarvam operation '{operation_name}' exhausted retries.")

    async def aclose(self) -> None:
        """Close pooled HTTP transport cleanly during app shutdown."""
        async with self._lock:
            if self._httpx_client is not None and not self._httpx_client.is_closed:
                await self._httpx_client.aclose()
            self._httpx_client = None
            self._sdk_client = None
