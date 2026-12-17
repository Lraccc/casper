"""A live check that the HUD bundle loads the way a browser loads it.

The page and its assets are fetched with no token header, because a
browser cannot put a header on a page navigation or on a subresource.
"""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from casper.core.config import UserSettings
from casper.core.events import EventBus
from casper.core.provider_trace import ProviderCallLog
from casper.hud.server import HudContext, HudServer
from casper.orchestration.runs import RunStore
from casper.permissions.composite import HudApprovalPrompt


def probe(url: str, headers: dict[str, str] | None = None):
    try:
        with urlopen(Request(url, headers=headers or {}), timeout=10) as r:
            body = r.read()
            return r.status, body, r.headers.get("Content-Type")
    except Exception as exc:
        return f"ERR {type(exc).__name__}: {exc}", b"", None


async def main() -> None:
    bus = EventBus()
    approval = HudApprovalPrompt(lambda t, d, r: bus.emit(t, d, request_id=r))
    ctx = HudContext(
        bus=bus,
        audit=None,
        runs=RunStore(),
        provider_calls=ProviderCallLog(),
        conversations=None,
        memory=None,
        intelligence=None,
        core=None,
        voice=None,
        settings=UserSettings(),
        settings_path=None,
        approval=approval,
        bundle_dir=Path(__file__).resolve().parents[1] / "hud" / "dist",
    )
    server = HudServer(ctx, port=0)
    await server.start()
    base = f"http://127.0.0.1:{server.port}"

    status, page, _ = await asyncio.to_thread(probe, base + "/")
    print(f"GET / -> {status}, {len(page)} bytes", flush=True)
    text = page.decode()
    for pattern, label in ((r'src="([^"]+\.js)"', "js"), (r'href="([^"]+\.css)"', "css")):
        found = re.search(pattern, text)
        if not found:
            print(f"no {label} in the page", flush=True)
            continue
        s, body, ct = await asyncio.to_thread(probe, base + found.group(1))
        print(f"GET {found.group(1)} -> {s}, {len(body)} bytes, {ct}", flush=True)

    await server.stop()


asyncio.run(main())
