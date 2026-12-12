"""The search credit accounting: what CASPER observed, and what the account says.

Milestone 8, Stage 1. Two numbers, never merged:

* **CASPER's observed usage** — always available, counted from the credit
  count each response carries.
* **The account's authoritative balance** — best effort. It may not answer on
  a free plan, and when it does not, the observed figure stands alone and
  says so.

The monthly totals are persisted, because the credits reset on the first of
the month: a single running total would compare one month against another.

Nothing here touches the network or spends a credit.
"""

from __future__ import annotations

import json

import pytest

from casper.providers.search import (
    SearchOptions,
    TavilySearchProvider,
    parse_account_usage,
)
from casper.providers.search_usage import (
    USAGE_FILENAME,
    AccountUsage,
    SearchUsageTracker,
    UsageTotals,
)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def tavily_payload(credits: int = 1) -> dict:
    """A Tavily response body with one result and a credit count."""
    return {
        "results": [
            {"title": "T", "url": "https://example.com/a", "content": "C", "score": 0.5}
        ],
        "usage": {"credits": credits},
    }


def transport_returning(payload: dict | None = None, *, status: int = 200):
    """A transport that answers with one canned response."""
    import httpx2

    async def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(status, json=payload if payload is not None else {})

    return httpx2.MockTransport(handler)


def provider(tracker: SearchUsageTracker, transport):
    """A Tavily provider with a fake credential and a fake transport."""
    from casper.core.credentials import InMemoryCredentialStore

    store = InMemoryCredentialStore()
    store.set("tavily", "tavily-test-key-0123456789")

    async def no_sleep(_seconds: float) -> None:
        return None

    return TavilySearchProvider(
        store, transport=transport, usage_tracker=tracker, sleep=no_sleep
    )


# --------------------------------------------------------------------------
# the tracker
# --------------------------------------------------------------------------


class TestTheTracker:
    def test_a_new_tracker_has_counted_nothing(self):
        tracker = SearchUsageTracker()
        assert tracker.session == UsageTotals()
        assert tracker.month_totals() == UsageTotals()

    def test_a_search_is_recorded(self):
        tracker = SearchUsageTracker()
        tracker.record(credits=1, searches=1)
        assert tracker.session.credits == 1
        assert tracker.session.searches == 1

    def test_the_session_total_accumulates(self):
        tracker = SearchUsageTracker()
        tracker.record(credits=1, searches=1)
        tracker.record(credits=2, searches=1)
        assert tracker.session.credits == 3
        assert tracker.session.searches == 2

    def test_the_month_total_accumulates(self):
        tracker = SearchUsageTracker()
        tracker.record(credits=1, searches=1)
        tracker.record(credits=2, searches=1)
        assert tracker.month_totals().credits == 3

    def test_the_uncertain_credits_are_kept_apart(self):
        """An estimate is not a measurement and must not read as one."""
        tracker = SearchUsageTracker()
        tracker.record(credits=1, searches=1)
        tracker.record(credits=0, searches=0, uncertain=1)
        assert tracker.session.credits == 1
        assert tracker.session.uncertain == 1

    def test_the_month_key_is_this_month(self):
        from datetime import date

        tracker = SearchUsageTracker()
        assert tracker.month_key() == date.today().strftime("%Y-%m")

    def test_a_older_month_is_kept_apart(self):
        tracker = SearchUsageTracker()
        tracker.record(credits=1, searches=1)
        tracker._months["1999-01"] = UsageTotals(credits=50, searches=20)
        assert tracker.month_totals("1999-01").credits == 50
        assert tracker.month_totals().credits == 1


class TestThePersistence:
    def test_the_monthly_totals_are_written_out(self, tmp_path):
        tracker = SearchUsageTracker(tmp_path / USAGE_FILENAME)
        tracker.record(credits=3, searches=2)
        assert (tmp_path / USAGE_FILENAME).exists()

    def test_the_totals_are_read_back_by_a_new_tracker(self, tmp_path):
        path = tmp_path / USAGE_FILENAME
        first = SearchUsageTracker(path)
        first.record(credits=3, searches=2)
        second = SearchUsageTracker(path)
        assert second.month_totals().credits == 3
        assert second.month_totals().searches == 2

    def test_the_session_total_is_not_persisted(self):
        """The session count starts fresh; the month count carries over."""
        tracker = SearchUsageTracker()
        tracker.record(credits=1, searches=1)
        assert tracker.session.credits == 1
        assert tracker.month_totals().credits == 1

    def test_the_file_holds_the_monthly_buckets(self, tmp_path):
        path = tmp_path / USAGE_FILENAME
        tracker = SearchUsageTracker(path)
        tracker.record(credits=3, searches=2)
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert raw["months"][tracker.month_key()]["credits"] == 3

    def test_a_file_that_cannot_be_read_starts_from_zero(self, tmp_path):
        path = tmp_path / USAGE_FILENAME
        path.write_text("not json at all", encoding="utf-8")
        tracker = SearchUsageTracker(path)
        assert tracker.month_totals() == UsageTotals()

    def test_a_file_that_cannot_be_written_does_not_break_the_count(self, tmp_path):
        tracker = SearchUsageTracker(tmp_path / "no-such-dir" / "x" / USAGE_FILENAME)
        tracker.record(credits=1, searches=1)
        assert tracker.session.credits == 1


class TestTheReport:
    def test_the_report_states_the_observed_session_figure(self):
        tracker = SearchUsageTracker()
        tracker.record(credits=2, searches=1)
        report = tracker.report()
        assert "this session" in report
        assert "2 credit(s)" in report

    def test_the_report_states_the_observed_month_figure(self):
        tracker = SearchUsageTracker()
        tracker.record(credits=2, searches=1)
        assert "this month" in tracker.report()

    def test_the_report_says_the_uncertain_figure_is_an_estimate(self):
        tracker = SearchUsageTracker()
        tracker.record(credits=0, searches=0, uncertain=1)
        report = tracker.report()
        assert "estimated" in report
        assert "unknown" in report

    def test_the_report_distinguishes_the_observed_from_the_authoritative(self):
        tracker = SearchUsageTracker()
        tracker.record(credits=2, searches=1)
        tracker.set_account_usage(
            AccountUsage(plan="researcher", plan_usage=42, plan_limit=1000)
        )
        report = tracker.report()
        assert "CASPER's observed count" in report
        assert "The account reports 42 of 1000 plan credits used" in report

    def test_the_report_says_so_when_the_balance_is_unavailable(self):
        tracker = SearchUsageTracker()
        tracker.record(credits=2, searches=1)
        report = tracker.report()
        assert "not available" in report

    def test_the_two_figures_are_never_added_together(self):
        tracker = SearchUsageTracker()
        tracker.record(credits=2, searches=1)
        tracker.set_account_usage(
            AccountUsage(plan="researcher", plan_usage=42, plan_limit=1000)
        )
        assert "44" not in tracker.report()


# --------------------------------------------------------------------------
# the provider's recording
# --------------------------------------------------------------------------


class TestTheProviderRecording:
    async def test_a_successful_search_records_the_actual_credits(self):
        tracker = SearchUsageTracker()
        tavily = provider(tracker, transport_returning(tavily_payload(credits=2)))
        await tavily.search(SearchOptions(query="python"))
        assert tracker.session.credits == 2
        assert tracker.session.searches == 1

    async def test_a_rate_limited_search_records_nothing(self):
        tracker = SearchUsageTracker()
        tavily = provider(tracker, transport_returning(status=429))
        from casper.core.errors import RateLimitedError

        with pytest.raises(RateLimitedError):
            await tavily.search(SearchOptions(query="python"))
        assert tracker.session.credits == 0
        assert tracker.session.uncertain == 0

    async def test_a_spent_credit_balance_records_nothing(self):
        tracker = SearchUsageTracker()
        tavily = provider(tracker, transport_returning(status=432))
        from casper.providers.search import SearchLimitError

        with pytest.raises(SearchLimitError):
            await tavily.search(SearchOptions(query="python"))
        assert tracker.session.credits == 0

    async def test_a_paid_limit_records_nothing(self):
        tracker = SearchUsageTracker()
        tavily = provider(tracker, transport_returning(status=433))
        from casper.providers.search import SearchLimitError

        with pytest.raises(SearchLimitError):
            await tavily.search(SearchOptions(query="python"))
        assert tracker.session.credits == 0

    async def test_a_response_without_a_credit_count_records_it_as_uncertain(self):
        tracker = SearchUsageTracker()
        tavily = provider(tracker, transport_returning({"results": []}))
        await tavily.search(SearchOptions(query="python"))
        assert tracker.session.credits == 0
        assert tracker.session.uncertain == 1
        assert tracker.session.searches == 1


# --------------------------------------------------------------------------
# billing safety
# --------------------------------------------------------------------------


class TestBillingSafety:
    def test_the_provider_reaches_no_billing_endpoint(self):
        """The set of reachable URLs is exactly the two search endpoints."""
        from casper.providers import search as search_module

        urls = [
            value
            for name, value in vars(search_module).items()
            if name.endswith("_URL") and isinstance(value, str)
        ]
        assert sorted(urls) == [
            "https://api.tavily.com/search",
            "https://api.tavily.com/usage",
        ]

    def test_the_allowed_endpoints_are_tavilys_two(self):
        """The allowlist is the two paths, and nothing else."""
        from casper.providers.search import TAVILY_ALLOWED_PATHS, TAVILY_HOST

        assert TAVILY_HOST == "api.tavily.com"
        assert set(TAVILY_ALLOWED_PATHS) == {"/search", "/usage"}

    def test_no_billing_word_appears_in_the_provider_source(self):
        from pathlib import Path

        import casper.providers.search as search_module

        source = Path(search_module.__file__).read_text(encoding="utf-8")
        for word in ("/billing", "/subscription", "/plan", "/upgrade", "/payment"):
            assert word not in source, word

    def test_the_account_balance_is_read_from_the_usage_endpoint(self):
        usage = parse_account_usage(
            {"account": {"current_plan": "researcher", "plan_usage": 5, "plan_limit": 1000}}
        )
        assert usage.plan == "researcher"
        assert usage.plan_usage == 5

    def test_an_unexpected_usage_payload_is_harmless(self):
        usage = parse_account_usage("nonsense")
        assert usage.plan_usage is None
        assert "not available" in usage.describe()
