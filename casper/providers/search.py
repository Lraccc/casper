"""The search provider: the boundary between CASPER and a web-search backend.

Search sits behind its own boundary, separate from the AI provider
(ARCHITECTURE.md §3.2). The model never chooses the backend and never names
a host: it asks for a query, and the configured provider turns that into
results. That is what keeps the search tool from becoming a general-purpose
HTTP client.

The abstraction is deliberately small — a neutral set of options, a cost
estimate, one method that searches — so a second backend is a new class and
not a new architecture. **Tavily** is the implementation that ships.

**The credential never leaves the credential store.** The provider reads the
API key at call time, registers it for redaction, and puts it in a header.
It is never logged, never returned, and never written into a result.

**Billing safety.** The only two endpoints this provider may ever reach are
the search endpoint and the usage endpoint. There is no billing, plan or
subscription endpoint here, and there is never going to be one: CASPER spends
the owner's free credits and nothing else. A `432` (the credits are spent)
and a `433` (a paid limit) are hard stops, not obstacles to route around.

**The endpoint is fixed, and the configuration cannot move it.** The only host
this provider may reach is `api.tavily.com`, and the only two paths are
`/search` and `/usage`. A configured endpoint naming anything else is refused
before a request is made, so a stray setting cannot send the API key to
another host. Redirects are not followed, for the same reason.

**A `434` is a capacity condition, not a billing one.** The backend is too
busy to serve the request; it refused the request, so it cost nothing. CASPER
stops and says so: it does not retry internally, does not change the search
depth, and does not reach for a paid tier.

**Credits.** A basic search costs one credit and an advanced search costs
two. The estimate is available before the request — so the owner can approve
a cost — and the actual count comes back with the response.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Protocol, runtime_checkable

from ..core.credentials import CredentialStore
from ..core.errors import (
    AuthError,
    CasperError,
    RateLimitedError,
    UnavailableError,
)
from ..core.logging import register_secret
from .search_usage import AccountUsage, SearchUsageTracker

logger = logging.getLogger("casper.providers.search")

#: The Tavily search endpoint.
TAVILY_SEARCH_URL = "https://api.tavily.com/search"

#: The Tavily account-usage endpoint. It reports the plan balance; it costs
#: no search credits, but it is rate-limited, so it is called at most once.
TAVILY_USAGE_URL = "https://api.tavily.com/usage"

#: The only host the search provider may ever reach.
TAVILY_HOST = "api.tavily.com"

#: The only paths it may reach on that host: the search endpoint and the
#: account-usage endpoint. Nothing else, and nothing on another host.
TAVILY_ALLOWED_PATHS = frozenset({"/search", "/usage"})

#: The most results Tavily will return for one query.
MAX_TAVILY_RESULTS = 20

#: What a search of each depth costs, in Tavily credits.
CREDIT_COSTS: dict[str, int] = {"basic": 1, "advanced": 2}

#: The search depths CASPER exposes. `fast` and `ultra-fast` cost the same
#: as `basic`, but they do not support `safe_search`, and nothing asked for
#: them, so they are not offered.
SEARCH_DEPTHS: tuple[str, ...] = ("basic", "advanced")

#: The time windows a search may be limited to.
TIME_RANGES: tuple[str, ...] = ("day", "week", "month", "year")

#: The common country codes, mapped to the names Tavily expects. A country
#: that is not here is passed through unchanged, so it fails loudly at
#: Tavily rather than being quietly ignored.
COUNTRY_NAMES: dict[str, str] = {
    "AE": "united arab emirates",
    "AT": "austria",
    "AU": "australia",
    "BE": "belgium",
    "BR": "brazil",
    "CA": "canada",
    "CH": "switzerland",
    "CN": "china",
    "DE": "germany",
    "DK": "denmark",
    "ES": "spain",
    "FI": "finland",
    "FR": "france",
    "GB": "united kingdom",
    "IE": "ireland",
    "IN": "india",
    "IT": "italy",
    "JP": "japan",
    "KR": "south korea",
    "MX": "mexico",
    "NL": "netherlands",
    "NO": "norway",
    "NZ": "new zealand",
    "PL": "poland",
    "PT": "portugal",
    "RU": "russia",
    "SE": "sweden",
    "TR": "turkey",
    "US": "united states",
    "ZA": "south africa",
}

#: The credit cost of a search that failed in a way that leaves the cost
#: unknown is still counted — at the estimate — but as *uncertain*.
_UNSET = object()


class SearchError(CasperError):
    """A search could not be completed.

    A separate class from `ProviderError` because a search failure is not a
    model-provider failure: it must not trigger the model's fallback chain.
    """


class SearchLimitError(SearchError):
    """The account cannot serve the request any further.

    `432` means the plan's credits are spent — the normal end of the month.
    `433` means a paid limit was reached. Both are hard stops: CASPER never
    retries them, never falls back to a paid tier, and never changes the
    account.
    """

    def __init__(self, message: str, *, code: int = 0, hint: str | None = None) -> None:
        super().__init__(message, hint=hint)
        #: The HTTP status that caused this.
        self.code = code


class SearchCapacityError(SearchError):
    """The backend refused the request because it is at capacity.

    A `434` is not a billing condition and not a spent credit balance: the
    request was refused, so it cost nothing. CASPER stops rather than
    retrying, because a retry is another attempt at a backend that is
    already too busy, and it must never turn into a paid request.
    """

    def __init__(self, message: str, *, code: int = 0, hint: str | None = None) -> None:
        super().__init__(message, hint=hint)
        #: The HTTP status that caused this.
        self.code = code


@dataclass(frozen=True, slots=True)
class SearchOptions:
    """What to search for, in neutral terms.

    These names are the backend's vocabulary, not any one backend's. A
    provider maps them to whatever it speaks; nothing above this boundary
    knows how.
    """

    query: str
    count: int = 10
    depth: str = "basic"
    freshness: str | None = None
    language: str | None = None
    language_strict: bool = False
    country: str | None = None
    safe_search: bool = False
    topic: str | None = None


@dataclass(frozen=True, slots=True)
class SearchCost:
    """What a search costs, in the provider's own unit."""

    amount: int
    unit: str = "credit"

    def describe(self) -> str:
        """One phrase for the owner."""
        plural = "" if self.amount == 1 else "s"
        return f"{self.amount} {self.unit}{plural}"


@dataclass(frozen=True, slots=True)
class SearchResult:
    """One result.

    Every field came from the web. The title, the URL and the description are
    content an author chose, not statements CASPER made.
    """

    title: str
    url: str
    description: str = ""
    score: float | None = None
    published_date: str = ""

    def to_dict(self) -> dict[str, Any]:
        """The result as plain data."""
        return {
            "title": self.title,
            "url": self.url,
            "description": self.description,
            "score": self.score,
            "published_date": self.published_date,
        }


@dataclass(frozen=True, slots=True)
class SearchResponse:
    """The results of one search."""

    results: tuple[SearchResult, ...] = ()
    query: str = ""
    #: The credits the provider actually charged.
    cost: SearchCost = SearchCost(0)
    #: What the search was estimated to cost before it ran.
    estimated_cost: SearchCost = SearchCost(0)
    #: The estimated credits of the attempts whose outcome was unknown.
    uncertain_cost: int = 0


@runtime_checkable
class SearchProvider(Protocol):
    """A web-search backend."""

    name: str

    def estimate_cost(self, options: SearchOptions) -> SearchCost:
        """What a search with these options costs, before it runs."""

    async def search(self, options: SearchOptions) -> SearchResponse: ...

    async def account_usage(self) -> AccountUsage | None:
        """What the account reports about its own balance, if it says."""

    async def close(self) -> None: ...


class TavilySearchProvider:
    """The Tavily Search API.

    The endpoint is fixed: the model supplies a query, not a URL, so this
    provider cannot be used to reach an arbitrary host.
    """

    name = "tavily"

    def __init__(
        self,
        credential_store: CredentialStore,
        *,
        credential_name: str = "tavily",
        base_url: str = TAVILY_SEARCH_URL,
        usage_url: str = TAVILY_USAGE_URL,
        timeout_seconds: float = 30.0,
        usage_tracker: SearchUsageTracker | None = None,
        max_rate_limit_retries: int = 2,
        max_server_retries: int = 1,
        max_network_retries: int = 1,
        retry_after_cap: float = 60.0,
        backoff_seconds: float = 0.5,
        transport: Any = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        """Bind the provider to a credential store.

        `transport` is an httpx2 transport, and exists for the tests: it lets
        a test answer the request without a network or a credential. `sleep`
        is the same idea for the retry delays.

        **The retry budgets are the approved policy**, not a suggestion: two
        retries for a rate limit (the request was rejected, so it cost
        nothing), one for a server error and one for a network failure (those
        may have cost a credit, so they are counted as uncertain).

        **The endpoint cannot be moved to another host.** `base_url` and
        `usage_url` are configuration values, but only Tavily's own two
        endpoints are accepted; anything else is refused here, before a
        request is made and before the API key is read.
        """
        self._credentials = credential_store
        self._credential_name = credential_name
        self._base_url = _checked_endpoint(base_url, "search", "/search")
        self._usage_url = _checked_endpoint(usage_url, "usage", "/usage")
        self._timeout = timeout_seconds
        self._tracker = usage_tracker
        self._max_rate_limit_retries = max_rate_limit_retries
        self._max_server_retries = max_server_retries
        self._max_network_retries = max_network_retries
        self._retry_after_cap = retry_after_cap
        self._backoff = backoff_seconds
        self._transport = transport
        self._sleep = sleep or asyncio.sleep
        self._client: Any = None
        self._account_usage: Any = _UNSET

    # -- credentials ------------------------------------------------------

    @property
    def usage_tracker(self) -> SearchUsageTracker | None:
        """The tracker the credits are counted in, when there is one."""
        return self._tracker

    def _api_key(self) -> str:
        """The API key from the credential store, registered for redaction."""
        key = self._credentials.get(self._credential_name)
        if not key:
            raise SearchError(
                f"no search credential named {self._credential_name!r} in the "
                "credential store",
                hint=(
                    "add the Tavily API key to the OS credential store under "
                    f"the name {self._credential_name!r}"
                ),
            )
        register_secret(key)
        return key

    # -- http -------------------------------------------------------------

    async def _client_instance(self) -> Any:
        """The HTTP client, created once."""
        if self._client is None:
            import httpx2

            self._client = httpx2.AsyncClient(
                timeout=self._timeout,
                transport=self._transport,
                # Redirects are not followed: a redirect is a way to send
                # the API key somewhere other than the endpoint that was
                # checked above.
                follow_redirects=False,
            )
        return self._client

    def _headers(self, key: str) -> dict[str, str]:
        """The headers every Tavily request carries."""
        return {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    # -- the neutral interface --------------------------------------------

    def estimate_cost(self, options: SearchOptions) -> SearchCost:
        """What a search with these options costs, before it runs."""
        return SearchCost(CREDIT_COSTS.get(options.depth, CREDIT_COSTS["basic"]))

    async def search(self, options: SearchOptions) -> SearchResponse:
        """Search the web and return the results."""
        if not options.query.strip():
            raise SearchError("the search query was empty")
        body = self._body(options)
        estimate = self.estimate_cost(options)
        key = self._api_key()
        client = await self._client_instance()
        headers = self._headers(key)

        rate_retries = 0
        server_retries = 0
        network_retries = 0
        uncertain = 0

        while True:
            try:
                response = await client.post(
                    self._base_url, json=body, headers=headers
                )
            except Exception as exc:
                # The request may or may not have run. Its cost is unknown,
                # so it is counted as uncertain rather than as nothing.
                uncertain += estimate.amount
                network_retries += 1
                if network_retries <= self._max_network_retries:
                    await self._sleep(self._backoff)
                    continue
                self._record(credits=0, searches=0, uncertain=uncertain)
                raise UnavailableError(
                    f"the search backend could not be reached: {exc}",
                    hint="the search did not run; check the network",
                ) from exc

            status = response.status_code

            if status == 429:
                # The request was rejected before it ran, so it cost nothing.
                if rate_retries < self._max_rate_limit_retries:
                    rate_retries += 1
                    await self._sleep(self._retry_after(response))
                    continue
                self._record(credits=0, searches=0, uncertain=uncertain)
                raise RateLimitedError(
                    "the search backend is rate limiting CASPER",
                    hint="wait a moment, or check the plan's quota",
                )

            if status == 432:
                self._record(credits=0, searches=0, uncertain=uncertain)
                raise SearchLimitError(
                    "the search account's free credits are spent",
                    code=432,
                    hint=(
                        "the credits reset on the first of the month. CASPER "
                        "will not spend any more of your money."
                    ),
                )

            if status == 433:
                self._record(credits=0, searches=0, uncertain=uncertain)
                raise SearchLimitError(
                    "the search account has reached a paid usage limit",
                    code=433,
                    hint=(
                        "CASPER never enables paid usage. Check the account "
                        "dashboard and turn pay-as-you-go off."
                    ),
                )

            if status == 434:
                # The backend is too busy to serve the request. It refused
                # the request, so it cost nothing. This is not a billing
                # condition and must not become one: no retry, no change of
                # depth, no paid tier. The owner can ask again later.
                self._record(credits=0, searches=0, uncertain=uncertain)
                raise SearchCapacityError(
                    "the search backend is at capacity",
                    code=434,
                    hint=(
                        "this is a temporary capacity limit, not a spent "
                        "credit balance. Try again later."
                    ),
                )

            if status == 401:
                self._record(credits=0, searches=0, uncertain=uncertain)
                raise AuthError(
                    "the search backend rejected the credential",
                    hint="check the Tavily API key in the OS credential store",
                )

            if 300 <= status < 400:
                # A redirect is not followed: it is a way to send the API
                # key somewhere other than the endpoint that was checked.
                # The request never ran, so it cost nothing.
                self._record(credits=0, searches=0, uncertain=uncertain)
                raise SearchError(
                    f"the search endpoint tried to redirect ({status})",
                    hint="CASPER does not follow redirects",
                )

            if status >= 500:
                # The search may have run before the server failed.
                uncertain += estimate.amount
                if server_retries < self._max_server_retries:
                    server_retries += 1
                    await self._sleep(self._backoff)
                    continue
                self._record(credits=0, searches=0, uncertain=uncertain)
                raise SearchError(
                    f"the search backend returned {status}",
                    hint="the search may or may not have been charged",
                )

            if status >= 400:
                # A rejected request costs nothing: it never ran.
                self._record(credits=0, searches=0, uncertain=uncertain)
                raise SearchError(
                    f"the search backend returned {status}",
                    hint="check the Tavily API key and the request",
                )

            try:
                payload = response.json()
            except Exception as exc:
                uncertain += estimate.amount
                self._record(credits=0, searches=0, uncertain=uncertain)
                raise SearchError(
                    "the search backend returned a response CASPER could not "
                    f"read: {exc}"
                ) from exc

            results, credits = parse_tavily_response(payload, options.query)
            if credits is None:
                # The search ran, but the backend did not say what it cost.
                uncertain += estimate.amount
                self._record(credits=0, searches=1, uncertain=uncertain)
                return SearchResponse(
                    results=results,
                    query=options.query,
                    cost=SearchCost(0),
                    estimated_cost=estimate,
                    uncertain_cost=uncertain,
                )

            self._record(credits=credits, searches=1, uncertain=uncertain)
            return SearchResponse(
                results=results,
                query=options.query,
                cost=SearchCost(credits),
                estimated_cost=estimate,
                uncertain_cost=uncertain,
            )

    async def account_usage(self) -> AccountUsage | None:
        """What the account reports about its own balance, if it says.

        Called at most once per session: Tavily limits this endpoint to ten
        requests per ten minutes. The answer is cached, and a failure is
        cached too — a missing balance is not worth asking for again.
        """
        if self._account_usage is not _UNSET:
            return self._account_usage  # type: ignore[return-value]

        self._account_usage = None
        try:
            key = self._api_key()
            client = await self._client_instance()
            response = await client.get(self._usage_url, headers=self._headers(key))
        except Exception as exc:
            logger.info(
                "the account balance could not be fetched",
                extra={"context": {"error": str(exc)}},
            )
            return None

        if response.status_code >= 400:
            logger.info(
                "the account balance is not available",
                extra={"context": {"status": response.status_code}},
            )
            return None

        try:
            payload = response.json()
        except Exception:
            return None
        self._account_usage = parse_account_usage(payload)
        return self._account_usage

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # -- the request ------------------------------------------------------

    def _body(self, options: SearchOptions) -> dict[str, Any]:
        """The neutral options as a Tavily request body.

        Every field here maps to something Tavily honours. `include_answer`,
        `include_raw_content` and `auto_parameters` are never sent: the first
        two add untrusted content for no benefit, and the third can silently
        raise the search depth to `advanced` and double the cost.
        `include_usage` is always sent — it is how the actual credit count
        comes back.
        """
        if options.depth not in SEARCH_DEPTHS:
            raise SearchError(
                f"the search depth {options.depth!r} is not one CASPER offers",
                hint=f"the depths are: {', '.join(SEARCH_DEPTHS)}",
            )
        if options.freshness and options.freshness not in TIME_RANGES:
            raise SearchError(
                f"the time range {options.freshness!r} is not one Tavily has",
                hint=f"the ranges are: {', '.join(TIME_RANGES)}",
            )
        if options.language_strict and not options.language:
            # Tavily answers 400 for this combination. Saying so here is
            # clearer than a remote error, and it costs nothing to check.
            raise SearchError(
                "a strict language filter needs a language",
                hint="give 'language' as well, or leave the filter off",
            )

        body: dict[str, Any] = {
            "query": options.query,
            "search_depth": options.depth,
            "max_results": max(1, min(options.count, MAX_TAVILY_RESULTS)),
            "include_usage": True,
        }
        if options.freshness:
            body["time_range"] = options.freshness
        if options.language:
            body["language"] = options.language
        if options.language_strict:
            body["filter_by_language"] = True
        if options.country:
            body["country"] = _country_name(options.country)
        if options.safe_search:
            if options.depth in ("fast", "ultra-fast"):
                # Not supported at this depth. Refused rather than dropped:
                # a parameter that silently does nothing is worse than one
                # that is refused.
                raise SearchError(
                    "safe search is not supported at this search depth",
                    hint="use the basic or advanced depth",
                )
            body["safe_search"] = True
        if options.topic:
            body["topic"] = options.topic
        return body

    # -- recording --------------------------------------------------------

    def _record(self, *, credits: int, searches: int, uncertain: int) -> None:
        """Record what the search cost."""
        if self._tracker is None:
            return
        self._tracker.record(credits=credits, searches=searches, uncertain=uncertain)

    # -- delays -----------------------------------------------------------

    def _retry_after(self, response: Any) -> float:
        """How long to wait before retrying a rate-limited request."""
        raw = response.headers.get("Retry-After")
        if raw:
            try:
                seconds = float(raw)
            except (TypeError, ValueError):
                # A date, or something else: use the ordinary backoff.
                seconds = self._backoff
            else:
                seconds = max(0.0, min(seconds, self._retry_after_cap))
            return seconds
        return self._backoff


def _checked_endpoint(url: str, purpose: str, required_path: str) -> str:
    """The endpoint, if it is one CASPER is allowed to reach.

    The provider may only ever talk to Tavily's own `/search` and `/usage`
    endpoints, and each one to its own path: a search is never posted to
    the usage endpoint. A configured URL naming another host, another path,
    or a plain-HTTP scheme is refused here — before a request is made and
    before the API key is read — so a stray setting cannot turn the search
    tool into a way to send the owner's key somewhere else.
    """
    from urllib.parse import urlsplit

    hint = f"the only endpoint CASPER may use is {TAVILY_SEARCH_URL}"
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise SearchError(
            f"the {purpose} endpoint must be an https URL, got {parts.scheme!r}",
            hint=hint,
        )
    if parts.hostname != TAVILY_HOST:
        raise SearchError(
            f"the {purpose} endpoint must be on {TAVILY_HOST}, got "
            f"{parts.hostname!r}",
            hint=hint,
        )
    if parts.port not in (None, 443):
        raise SearchError(
            f"the {purpose} endpoint must use the default https port, got "
            f"{parts.port}",
            hint=hint,
        )
    if parts.path != required_path or required_path not in TAVILY_ALLOWED_PATHS:
        raise SearchError(
            f"the {purpose} endpoint must be {required_path}, got {parts.path!r}",
            hint=hint,
        )
    if parts.query or parts.fragment:
        raise SearchError(
            f"the {purpose} endpoint must not carry a query or a fragment",
            hint=hint,
        )
    return url


def _country_name(country: str) -> str:
    """The country as Tavily spells it.

    A two-letter code that CASPER knows is translated; anything else is
    passed through unchanged, so an unmapped value fails at Tavily rather
    than being quietly ignored.
    """
    candidate = country.strip()
    if len(candidate) == 2:
        return COUNTRY_NAMES.get(candidate.upper(), candidate)
    return candidate


def parse_tavily_response(
    payload: Any, query: str = ""
) -> tuple[tuple[SearchResult, ...], int | None]:
    """Turn Tavily's JSON into results and a credit count.

    A malformed payload yields no results rather than an exception: a search
    that returns nothing usable is a recoverable outcome the model can report,
    not a crash. The credit count is `None` when the response did not carry
    one — the cost is then unknown, not zero.
    """
    if not isinstance(payload, dict):
        return (), None

    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raw_results = []

    results: list[SearchResult] = []
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        title = item.get("title")
        url = item.get("url")
        if not isinstance(title, str) or not isinstance(url, str):
            continue
        if not title.strip() or not url.strip():
            continue
        description = item.get("content")
        if not isinstance(description, str):
            description = ""
        score = item.get("score")
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            score = None
        published = item.get("published_date")
        if not isinstance(published, str):
            published = ""
        results.append(
            SearchResult(
                title=title,
                url=url,
                description=description,
                score=float(score) if score is not None else None,
                published_date=published,
            )
        )

    usage = payload.get("usage")
    credits: int | None = None
    if isinstance(usage, dict):
        raw = usage.get("credits")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            credits = None
        else:
            credits = int(raw)

    return tuple(results), credits


def parse_account_usage(payload: Any) -> AccountUsage:
    """Turn Tavily's usage report into an `AccountUsage`.

    Everything is optional: a plan that answers with something else still
    yields what it did say.
    """
    if not isinstance(payload, dict):
        return AccountUsage()
    account = payload.get("account")
    account = account if isinstance(account, dict) else {}
    key = payload.get("key")
    key = key if isinstance(key, dict) else {}

    def _as_int(value: Any) -> int | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return int(value)

    plan = account.get("current_plan")
    return AccountUsage(
        plan=plan if isinstance(plan, str) else "",
        plan_usage=_as_int(account.get("plan_usage")),
        plan_limit=_as_int(account.get("plan_limit")),
        key_usage=_as_int(key.get("usage")),
    )


class SearchProviderRegistry:
    """The search backends CASPER knows, by name.

    A new backend is a new class and one line here. Nothing above this
    registry changes: the tool holds a provider, not a backend.
    """

    def __init__(self) -> None:
        self._providers: dict[str, type[Any]] = {}
        self.register(TavilySearchProvider)

    def register(self, provider_class: type[Any]) -> None:
        """Register a backend class under its `name`."""
        name = getattr(provider_class, "name", "")
        if not name:
            raise ValueError("a search provider needs a name")
        self._providers[name] = provider_class

    def names(self) -> tuple[str, ...]:
        """The registered backend names."""
        return tuple(sorted(self._providers))

    def create(self, name: str, credential_store: CredentialStore, **kwargs: Any) -> Any:
        """Build the named backend."""
        provider_class = self._providers.get(name)
        if provider_class is None:
            raise SearchError(
                f"unknown search provider {name!r}",
                hint=f"known providers: {', '.join(self.names())}",
            )
        return provider_class(credential_store, **kwargs)


#: The registry the CLI builds providers from.
SEARCH_PROVIDERS = SearchProviderRegistry()


__all__ = [
    "CREDIT_COSTS",
    "MAX_TAVILY_RESULTS",
    "SEARCH_DEPTHS",
    "SEARCH_PROVIDERS",
    "TAVILY_ALLOWED_PATHS",
    "TAVILY_HOST",
    "TAVILY_SEARCH_URL",
    "TAVILY_USAGE_URL",
    "TIME_RANGES",
    "AuthError",
    "RateLimitedError",
    "SearchCapacityError",
    "SearchCost",
    "SearchError",
    "SearchLimitError",
    "SearchOptions",
    "SearchProvider",
    "SearchProviderRegistry",
    "SearchResponse",
    "SearchResult",
    "TavilySearchProvider",
    "UnavailableError",
    "parse_account_usage",
    "parse_tavily_response",
]
