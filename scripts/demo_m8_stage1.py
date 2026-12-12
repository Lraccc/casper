"""A demonstration of the Stage 1 behaviour, for the owner's review.

Everything here runs against `httpx2.MockTransport`: no network call, no
credential, no credit spent. It shows the four things the owner asked to see:

1. the credit accounting — the estimate before the approval, the actual after;
2. the retry handling — a rate limit retried, a server error retried once;
3. the hard stops — 432 and 433 ending the search immediately;
4. the capacity stop — 434 ending the search immediately, with no retry;
5. that no credential reaches the output, the logs or the audit trail;
6. that the only reachable endpoints are Tavily's `/search` and `/usage`;
7. that a configured endpoint cannot be moved off Tavily.

Run it with:
    ./.venv/Scripts/python.exe scripts/demo_m8_stage1.py
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx2

from casper.core.credentials import InMemoryCredentialStore
from casper.core.logging import configure_logging
from casper.permissions.audit import AuditLog
from casper.providers.search import (
    SearchOptions,
    SearchProviderRegistry,
    TavilySearchProvider,
)
from casper.providers.search_usage import SearchUsageTracker
from casper.tools.search import web_search, web_search_tool

FAKE_KEY = "tavily-demo-key-0123456789"


def line(text: str = "") -> None:
    print(text)


def head(text: str) -> None:
    line()
    line(f"=== {text} ===")


def transport(handler):
    return httpx2.MockTransport(handler)


def make_provider(handler, tracker=None):
    store = InMemoryCredentialStore()
    store.set("tavily", FAKE_KEY)

    async def no_sleep(_seconds: float) -> None:
        return None

    return TavilySearchProvider(
        store,
        transport=transport(handler),
        usage_tracker=tracker,
        sleep=no_sleep,
    )


def ok_payload(credits=1):
    return {
        "results": [
            {"title": "Example", "url": "https://example.com/a", "content": "Body."}
        ],
        "usage": {"credits": credits},
    }


async def demo_credit_accounting() -> None:
    head("1. Credit accounting")

    tracker = SearchUsageTracker()
    calls = []

    async def handler(request):
        calls.append(request)
        return httpx2.Response(200, json=ok_payload(credits=1))

    provider = make_provider(handler, tracker)
    tool = web_search_tool(provider)

    basic = SearchOptions(query="python asyncio")
    advanced = SearchOptions(query="python asyncio", depth="advanced")

    line(f"estimate, basic:    {provider.estimate_cost(basic).describe()}")
    line(f"estimate, advanced: {provider.estimate_cost(advanced).describe()}")
    line()
    line("what the owner is asked:")
    line(f"  {tool.target_detail({'query': 'python asyncio'})}")
    line(f"  {tool.target_detail({'query': 'python asyncio', 'depth': 'advanced'})}")
    line()

    response = await provider.search(basic)
    line(f"body sent: {json.loads(calls[0].content.decode())}")
    line(f"actual credits reported by the provider: {response.cost.amount}")
    line(f"estimated before the request:           {response.estimated_cost.amount}")
    line()
    line("the tool output the model reads:")
    output = await web_search({"query": "python asyncio"}, None, provider)
    for text_line in output.splitlines():
        line(f"  {text_line}")


async def demo_retries() -> None:
    head("2. Retry handling")

    async def rate_limited(request):
        return httpx2.Response(429, json={}, headers={"Retry-After": "12"})

    attempts = {"n": 0}
    waits: list[float] = []

    async def handler(request):
        attempts["n"] += 1
        if attempts["n"] < 3:
            return httpx2.Response(429, json={}, headers={"Retry-After": "12"})
        return httpx2.Response(200, json=ok_payload())

    async def sleeper(seconds):
        waits.append(seconds)

    store = InMemoryCredentialStore()
    store.set("tavily", FAKE_KEY)
    tracker = SearchUsageTracker()
    provider = TavilySearchProvider(
        store,
        transport=transport(handler),
        usage_tracker=tracker,
        sleep=sleeper,
    )
    response = await provider.search(SearchOptions(query="python"))
    line(f"429 twice, then success: attempts={attempts['n']}")
    line(f"waits, honouring Retry-After: {waits}")
    line(f"credits charged: {response.cost.amount}")
    line(f"tracker: {tracker.session.to_dict()}")

    line()
    server = {"n": 0}

    async def server_handler(request):
        server["n"] += 1
        return httpx2.Response(500, json={})

    tracker2 = SearchUsageTracker()
    provider2 = make_provider(server_handler, tracker2)
    try:
        await provider2.search(SearchOptions(query="python"))
    except Exception as exc:
        line(f"500 twice: attempts={server['n']} ({type(exc).__name__})")
    line(f"tracker: {tracker2.session.to_dict()}  <- uncertain, not confirmed")

    line()
    tracker3 = SearchUsageTracker()
    provider3 = make_provider(lambda r: httpx2.Response(429, json={}), tracker3)
    try:
        await provider3.search(SearchOptions(query="python"))
    except Exception as exc:
        line(f"429 that never clears: {type(exc).__name__}")
    line(f"tracker: {tracker3.session.to_dict()}  <- a rejected request is free")


async def demo_hard_stops() -> None:
    head("3. The hard stops (432 and 433)")

    for status, code in ((432, "credits exhausted"), (433, "paid limit reached")):
        calls = {"n": 0}

        async def handler(request, status=status):
            calls["n"] += 1
            return httpx2.Response(status, json={})

        tracker = SearchUsageTracker()
        provider = make_provider(handler, tracker)
        try:
            await provider.search(SearchOptions(query="python"))
        except Exception as exc:
            line(f"HTTP {status} ({code}):")
            line(f"  raised: {type(exc).__name__} (code {getattr(exc, 'code', '?')})")
            line(f"  message: {exc}")
        line(f"  attempts: {calls['n']}  <- no retry, no paid fallback")
        line(f"  tracker: {tracker.session.to_dict()}  <- nothing charged")
        line()


async def demo_capacity_stop() -> None:
    head("4. The capacity stop (434)")

    calls = {"n": 0}
    seen = []

    async def handler(request):
        calls["n"] += 1
        seen.append(str(request.url).split("?")[0])
        return httpx2.Response(434, json={})

    tracker = SearchUsageTracker()
    provider = make_provider(handler, tracker)
    try:
        await provider.search(SearchOptions(query="python", depth="advanced"))
    except Exception as exc:
        line(f"  raised: {type(exc).__name__} (code {getattr(exc, 'code', '?')})")
        line(f"  message: {exc}")
    line(f"  attempts: {calls['n']}  <- no retry, no depth change")
    line(f"  urls reached: {sorted(set(seen))}  <- no other endpoint")
    line(f"  tracker: {tracker.session.to_dict()}  <- nothing charged")
    line()


async def demo_credentials() -> None:
    head("5. Credentials never leak")

    stream = io.StringIO()
    configure_logging("info", stream=stream)

    tracker = SearchUsageTracker()
    provider = make_provider(lambda r: httpx2.Response(200, json=ok_payload()), tracker)
    output = await web_search({"query": "python"}, None, provider)

    audit = AuditLog()
    from casper.core.models import Decision, PermissionTier, PermissionDecision

    audit.record(
        PermissionDecision(
            tool="web_search",
            tier=PermissionTier.SENSITIVE,
            decision=Decision.APPROVED,
            reason="you said yes",
            arguments={"query": "python"},
            agent="research",
        )
    )
    logging.getLogger("casper.demo").info("the key is %s", FAKE_KEY)
    logs = stream.getvalue()

    checks = {
        "tool output": output,
        "audit trail": json.dumps(audit.entries[0].to_dict(), default=str),
        "log lines": logs,
        "usage report": tracker.report(),
    }
    for where, text in checks.items():
        leaked = FAKE_KEY in text
        line(f"  key in the {where:<14}: {'YES - LEAK' if leaked else 'no'}")
    line()
    line("the usage report:")
    for text_line in tracker.report().splitlines():
        line(f"  {text_line}")


async def demo_billing_safety() -> None:
    head("6. Billing safety")

    seen = []

    async def handler(request):
        seen.append(str(request.url).split("?")[0])
        if request.url.path.endswith("/usage"):
            return httpx2.Response(
                200,
                json={
                    "key": {"usage": 12},
                    "account": {
                        "current_plan": "researcher",
                        "plan_usage": 42,
                        "plan_limit": 1000,
                    },
                },
            )
        return httpx2.Response(200, json=ok_payload())

    tracker = SearchUsageTracker()
    provider = make_provider(handler, tracker)
    await provider.search(SearchOptions(query="python"))
    await provider.account_usage()
    line(f"every URL CASPER reached: {sorted(set(seen))}")
    line("no billing, subscription, plan or payment endpoint is reachable.")


async def demo_endpoint_security() -> None:
    head("7. The endpoint is fixed")

    for url in (
        "http://169.254.169.254/latest/meta-data",
        "https://evil.example.com/search",
        "https://api.tavily.com/billing",
        "https://api.tavily.com:8443/search",
    ):
        store = InMemoryCredentialStore()
        store.set("tavily", FAKE_KEY)
        try:
            TavilySearchProvider(store, base_url=url)
            line(f"  {url}: ACCEPTED  <- this would be a problem")
        except Exception as exc:
            line(f"  {url}: refused ({type(exc).__name__})")

    line()
    seen = []

    async def handler(request):
        seen.append(str(request.url).split("?")[0])
        if request.url.path.endswith("/usage"):
            return httpx2.Response(200, json={"account": {"plan_usage": 42}})
        return httpx2.Response(200, json=ok_payload())

    store = InMemoryCredentialStore()
    store.set("tavily", FAKE_KEY)
    provider = TavilySearchProvider(
        store, transport=transport(handler), base_url="https://api.tavily.com/search"
    )
    await provider.search(SearchOptions(query="python"))
    await provider.account_usage()
    line(f"  every URL CASPER reached: {sorted(set(seen))}")
    line()


async def main() -> int:
    await demo_credit_accounting()
    await demo_retries()
    await demo_hard_stops()
    await demo_capacity_stop()
    await demo_credentials()
    await demo_billing_safety()
    await demo_endpoint_security()
    line()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
