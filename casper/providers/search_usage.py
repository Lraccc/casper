"""Search credit accounting: what CASPER observed, and what the account says.

Two different numbers, and they are never merged:

* **CASPER's observed usage** — the credits CASPER's own requests reported,
  plus the estimated credits for the requests whose outcome is unknown. It is
  always available: it is counted from the credit count each response
  carries.
* **The account's authoritative balance** — what Tavily says the account has
  spent against the plan's limit. It is best effort: the endpoint may not
  answer on a free plan, and when it does not, the observed figure stands
  alone and says so.

**The observed totals are kept per calendar month**, because the credits
reset on the first of the month. A single running total would compare one
month against another, which is the number the owner most needs to be able
to trust.

The store is a small JSON file under the data directory — the same plain-file
pattern the audit log uses. No new dependency, one file.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

logger = logging.getLogger("casper.providers.search_usage")

#: The name of the file the monthly totals live in.
USAGE_FILENAME = "search_usage.json"


@dataclass(frozen=True, slots=True)
class UsageTotals:
    """What CASPER observed over a period."""

    #: The credits the provider reported.
    credits: int = 0
    #: The searches that returned a result.
    searches: int = 0
    #: The estimated credits for the requests whose outcome is unknown.
    uncertain: int = 0

    def to_dict(self) -> dict[str, int]:
        """The totals as plain data."""
        return {
            "credits": self.credits,
            "searches": self.searches,
            "uncertain": self.uncertain,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> UsageTotals:
        """The totals from plain data, ignoring anything unexpected."""
        if not isinstance(raw, dict):
            return cls()
        return cls(
            credits=_as_int(raw.get("credits")),
            searches=_as_int(raw.get("searches")),
            uncertain=_as_int(raw.get("uncertain")),
        )


@dataclass(frozen=True, slots=True)
class AccountUsage:
    """What the account reports about its own consumption."""

    #: The plan the account is on, when the account says.
    plan: str = ""
    #: The plan credits used, when the account says.
    plan_usage: int | None = None
    #: The plan's credit limit, when the account says.
    plan_limit: int | None = None
    #: The credits used by this API key, when the account says.
    key_usage: int | None = None

    def describe(self) -> str:
        """One line for the owner."""
        if self.plan_usage is None:
            return (
                "The account balance is not available here; the figures above "
                "are CASPER's own observed counts."
            )
        if self.plan_limit:
            used = f"{self.plan_usage} of {self.plan_limit} plan credits"
        else:
            used = f"{self.plan_usage} plan credits"
        line = f"The account reports {used} used"
        if self.plan:
            line += f" (plan: {self.plan})"
        if self.key_usage is not None:
            line += f"; this key has used {self.key_usage}"
        return line + "."


def _as_int(value: Any) -> int:
    """A whole number, or zero."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return int(value)


class SearchUsageTracker:
    """The credits CASPER has observed: this session, and this month.

    `path` is where the monthly totals are persisted. A tracker with no path
    keeps the totals in memory only, which is what a test wants.
    """

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._session = UsageTotals()
        self._months: dict[str, UsageTotals] = {}
        self._account: AccountUsage | None = None
        self._load()

    # -- recording ---------------------------------------------------------

    def record(
        self,
        *,
        credits: int = 0,
        searches: int = 0,
        uncertain: int = 0,
    ) -> None:
        """Record one search.

        `credits` are the ones the provider reported. `uncertain` are the
        estimated credits for a request whose outcome is unknown: they are
        kept apart, because an estimate is not a measurement and must not
        read as one.
        """
        self._session = _add(
            self._session,
            credits=credits,
            searches=searches,
            uncertain=uncertain,
        )
        key = self.month_key()
        self._months[key] = _add(
            self._months.get(key, UsageTotals()),
            credits=credits,
            searches=searches,
            uncertain=uncertain,
        )
        self._save()

    def set_account_usage(self, usage: AccountUsage | None) -> None:
        """Record what the account says about its own balance."""
        self._account = usage

    # -- reading -----------------------------------------------------------

    @property
    def session(self) -> UsageTotals:
        """What CASPER has observed since it started."""
        return self._session

    @property
    def account(self) -> AccountUsage | None:
        """What the account reported, if it answered."""
        return self._account

    def month_key(self) -> str:
        """The current calendar month, as `YYYY-MM`."""
        return date.today().strftime("%Y-%m")

    def month_totals(self, key: str | None = None) -> UsageTotals:
        """The totals for one month, by default this one."""
        return self._months.get(key or self.month_key(), UsageTotals())

    def report(self) -> str:
        """The report the owner reads: observed, then authoritative.

        The two are reported separately and are never added together: one is
        what CASPER saw, the other is what the account says.
        """
        lines = [
            f"Search credits this session (CASPER's observed count): "
            f"{_describe(self._session)}.",
            f"Search credits this month, {self.month_key()} "
            f"(CASPER's observed count): {_describe(self.month_totals())}.",
        ]
        if self._account is None:
            lines.append(
                "The account balance is not available here; the figures above "
                "are CASPER's own observed counts."
            )
        else:
            lines.append(self._account.describe())
        return "\n".join(lines)

    # -- persistence -------------------------------------------------------

    def _load(self) -> None:
        """Read the monthly totals back, if the file is there."""
        if self._path is None or not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            # A counter that cannot be read starts from zero; it must not
            # stop CASPER from working.
            logger.warning(
                "the search usage file could not be read",
                extra={"context": {"path": str(self._path), "error": str(exc)}},
            )
            return
        months = raw.get("months") if isinstance(raw, dict) else None
        if not isinstance(months, dict):
            return
        for key, value in months.items():
            if isinstance(key, str):
                self._months[key] = UsageTotals.from_dict(value)

    def _save(self) -> None:
        """Write the monthly totals out."""
        if self._path is None:
            return
        payload = {
            "months": {
                key: totals.to_dict() for key, totals in sorted(self._months.items())
            }
        }
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            # Write to a temporary file and move it into place: a crash
            # halfway through must not leave a half-written counter behind.
            temporary = self._path.with_name(self._path.name + ".tmp")
            temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            temporary.replace(self._path)
        except OSError as exc:
            logger.warning(
                "the search usage file could not be written",
                extra={"context": {"path": str(self._path), "error": str(exc)}},
            )


def _describe(totals: UsageTotals) -> str:
    """The totals as one sentence."""
    text = f"{totals.credits} credit(s) across {totals.searches} search(es)"
    if totals.uncertain:
        text += f", plus {totals.uncertain} estimated for a request whose outcome is unknown"
    return text


def _add(
    totals: UsageTotals,
    *,
    credits: int,
    searches: int,
    uncertain: int,
) -> UsageTotals:
    """The totals plus one search."""
    return UsageTotals(
        credits=totals.credits + credits,
        searches=totals.searches + searches,
        uncertain=totals.uncertain + uncertain,
    )


__all__ = [
    "USAGE_FILENAME",
    "AccountUsage",
    "SearchUsageTracker",
    "UsageTotals",
]
