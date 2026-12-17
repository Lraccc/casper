"""The HUD: the core's local web interface.

The HUD is a React single-page app, built by Node and served by the core
process over loopback. This package holds the core's half: the HTTP
server, the event stream, and the read-only projections the app renders.

**The HUD holds no authoritative state.** Every fact it shows is read from
the core at the moment it is asked for, and every action it takes goes
through the same gate a terminal action goes through. A surface that
cached a decision the gate had not made would be a second source of truth
about what happened.
"""

from .server import TOKEN_HEADER, HudContext, HudServer

__all__ = ["TOKEN_HEADER", "HudContext", "HudServer"]
