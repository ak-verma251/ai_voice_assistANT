"""FastAPI routes package for HunarLink Voice Gateway."""

from .rest_voice import router as rest_voice_router
from .ws_voice import router as ws_voice_router

__all__ = ["rest_voice_router", "ws_voice_router"]
