"""AI provider adapters.

The provider boundary lives here: nothing above it knows which vendor answers
a request (ARCHITECTURE.md §3.2). The v1 adapter is a thin client over the
OpenAI-compatible chat API (D9–D11).
"""

from .base import Capability, ModelInfo, Provider
from .events import (
    EventKind,
    ProviderEvent,
    ToolCallRequest,
    ToolSchema,
    Usage,
)
from .openai_compat import OpenAICompatibleProvider, ProviderSettings

__all__ = [
    "Capability",
    "EventKind",
    "ModelInfo",
    "OpenAICompatibleProvider",
    "Provider",
    "ProviderEvent",
    "ProviderSettings",
    "ToolCallRequest",
    "ToolSchema",
    "Usage",
]
