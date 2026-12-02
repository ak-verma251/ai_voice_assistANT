"""FastAPI application entrypoint for the HunarLink Voice Assistant Gateway."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .voice.config import VoiceSettings, get_voice_settings
from .voice.routes import rest_voice_router, ws_voice_router
from .voice.runtime import VoiceGatewayRuntime


def create_voice_app(
    *,
    runtime: Optional[VoiceGatewayRuntime] = None,
    settings: Optional[VoiceSettings] = None,
) -> FastAPI:
    """Create configured FastAPI app with lifespan warmup/shutdown and voice routes."""
    resolved_settings = settings or get_voice_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        gw_runtime = runtime or VoiceGatewayRuntime(settings=resolved_settings)
        app.state.voice_runtime = gw_runtime
        await gw_runtime.warmup()
        try:
            yield
        finally:
            await gw_runtime.aclose()

    app = FastAPI(
        title="HunarLink Real-Time Multilingual AI Voice Gateway",
        version="1.0.0",
        description="Sarvam AI (Saaras v4 + Bulbul v4 Flash) + Google Gemini streaming voice gateway.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.get_cors_origins_list(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    app.include_router(rest_voice_router)
    app.include_router(ws_voice_router)
    return app


app = create_voice_app()
