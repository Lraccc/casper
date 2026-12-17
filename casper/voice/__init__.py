"""CASPER's voice interface.

Voice turns audio into requests and streams into audio. It is an optional
interface: the core never imports this package, and importing it works
with none of the voice extras installed.

The one thing to know about it: **voice never approves anything.** A
spoken "yes" is not authorisation. There is no path from a transcript to a
permission decision anywhere in this package.
"""

from __future__ import annotations

from .errors import VoiceError
from .pipeline import (
    BLOCKED,
    IDLE,
    LISTENING,
    SPEAKING,
    STATES,
    THINKING,
    VoicePipeline,
)
from .subsystem import VoiceSubsystem

__all__ = [
    "BLOCKED",
    "IDLE",
    "LISTENING",
    "SPEAKING",
    "STATES",
    "THINKING",
    "VoiceError",
    "VoicePipeline",
    "VoiceSubsystem",
]
