"""The voice error.

One type for the whole subsystem: a voice failure is a degradation, not a
crash. The caller catches this one name and falls back to text.
"""

from __future__ import annotations

from ..core.errors import CasperError


class VoiceError(CasperError):
    """A voice component could not do its job."""


__all__ = ["VoiceError"]
