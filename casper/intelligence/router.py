"""The Model Router: which model handles a request.

Selection order, following [ARCHITECTURE.md](ARCHITECTURE.md) §3.3:

1. **Explicit override** — the owner pinned a model with `/model`. It wins
   over everything else.
2. **Task category** — the classifier's category, matched against the
   configuration's task-specific assignment.
3. **The configured default** — when no assignment covers the category.

**What the router will not do.** It will not select a model that is
unavailable, that does not support a capability the request needs, or that is
not in the registry. When it cannot find a confident answer it uses the
configured default and *says so* — the selection always carries the reason,
because a router that silently downgrades a model changes what the owner gets
without telling them (§3.3).

**No fallback chain.** D11: one provider, no fallback chain. The router
selects; the provider adapter retries. A failure is reported, not rerouted.
The `Selection` carries the candidate list so a future chain has somewhere to
live, but nothing walks it today.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from ..core.errors import ConfigError
from ..providers.base import Capability
from .classifier import Classification
from .registry import ModelEntry, ModelRegistry
from .tasks import TaskCategory

logger = logging.getLogger("casper.intelligence.router")


@dataclass(frozen=True, slots=True)
class Selection:
    """The chosen model, and why."""

    model: str
    category: str
    reason: str
    #: Whether the configured default was used because nothing better matched.
    is_default: bool = False
    #: The candidates that were considered, best first.
    candidates: tuple[str, ...] = ()
    #: The entry for the chosen model, when the registry knows it.
    entry: ModelEntry | None = None
    #: The models that were skipped by the policy filter, and why.
    filtered: tuple[str, ...] = ()

    def explain(self) -> str:
        """A sentence the owner can read."""
        return self.reason


@dataclass(frozen=True, slots=True)
class RoutingConfig:
    """Which model serves which task.

    `default` is the model every request falls back to. The rest are
    task-specific assignments; a category with no assignment uses the
    default, transparently.

    `agent_defaults` is the agent-default signal: a model an agent prefers,
    by agent name. It is consulted after the task assignment, so a
    task-specific assignment still wins over an agent's preference.

    `policy_filter` is the policy signal: models the policy layer forbids
    from serving a request. A filtered model is skipped, and the skip is
    reported.
    """

    default: str
    assignments: dict[str, str] = None  # type: ignore[assignment]
    #: The model each agent prefers, by agent name.
    agent_defaults: dict[str, str] = None  # type: ignore[assignment]
    #: The models the policy layer forbids, by task category. `""` means
    #: every category.
    policy_filter: dict[str, tuple[str, ...]] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if not self.default.strip():
            raise ConfigError(
                "no default model is configured",
                hint="set provider_model, or a [models] table with a default",
            )
        if self.assignments is None:
            object.__setattr__(self, "assignments", {})
        if self.agent_defaults is None:
            object.__setattr__(self, "agent_defaults", {})
        if self.policy_filter is None:
            object.__setattr__(self, "policy_filter", {})

    def model_for(self, category: str) -> tuple[str, bool]:
        """The model for a category, and whether it is the default."""
        assigned = self.assignments.get(category)
        if assigned:
            return assigned, False
        return self.default, True

    def agent_default(self, agent: str) -> str:
        """The model an agent prefers, or `""` when it has no preference."""
        return self.agent_defaults.get(agent, "")

    def filtered_for(self, category: str) -> tuple[str, ...]:
        """The models the policy forbids for a category."""
        models = set(self.policy_filter.get("", ()))
        models.update(self.policy_filter.get(category, ()))
        return tuple(sorted(models))


class ModelRouter:
    """Chooses a model for a request, and explains the choice."""

    def __init__(
        self,
        registry: ModelRegistry,
        config: RoutingConfig,
    ) -> None:
        self._registry = registry
        self._config = config

    @property
    def registry(self) -> ModelRegistry:
        """The models the router chooses from."""
        return self._registry

    @property
    def config(self) -> RoutingConfig:
        """The routing configuration."""
        return self._config

    def route(
        self,
        classification: Classification,
        *,
        override: str | None = None,
        required_capabilities: tuple[Capability, ...] = (Capability.STREAMING,),
        agent: str = "",
    ) -> Selection:
        """Choose a model for a classified request.

        `override` is the owner's explicit choice; it wins over the
        configuration. `required_capabilities` are what the request needs —
        a model that cannot do them is not selected. `agent` is the agent
        handling the request, which brings the agent-default signal with
        it.
        """
        if override:
            return self._select_override(override, classification)

        filtered = self._config.filtered_for(classification.category)
        candidates = self._candidates(classification.category, agent)
        assigned, used_default = self._config.model_for(classification.category)
        agent_default = self._config.agent_default(agent) if agent else ""

        for model_id in candidates:
            if model_id in filtered:
                logger.warning(
                    "the policy filtered this model out",
                    extra={
                        "context": {
                            "model": model_id,
                            "category": classification.category,
                        }
                    },
                )
                continue
            entry = self._registry.get(model_id)
            if entry is None:
                logger.warning(
                    "the configured model is not in the registry",
                    extra={"context": {"model": model_id}},
                )
                continue
            if not entry.is_available():
                logger.warning(
                    "the configured model is unavailable",
                    extra={"context": {"model": model_id}},
                )
                continue
            missing = [
                capability.value
                for capability in required_capabilities
                if not entry.supports(capability)
            ]
            if missing:
                logger.warning(
                    "the configured model does not support a required capability",
                    extra={
                        "context": {
                            "model": model_id,
                            "missing": ", ".join(missing),
                        }
                    },
                )
                continue
            if model_id == assigned and not used_default:
                return self._selection(
                    model_id,
                    classification,
                    entry,
                    candidates,
                    filtered,
                    f"{classification.reason()}, and {model_id} is configured for it",
                )
            if model_id == agent_default:
                return self._selection(
                    model_id,
                    classification,
                    entry,
                    candidates,
                    filtered,
                    f"{classification.reason()}, and the {agent} agent prefers {model_id}",
                )
            if model_id != self._config.default:
                # A model registered for this task, but not the configured
                # assignment for it.
                return self._selection(
                    model_id,
                    classification,
                    entry,
                    candidates,
                    filtered,
                    f"{classification.reason()}, and {model_id} is registered for it",
                )
            # The default answered a task it was not assigned to. That is a
            # fallback, and it says so — whether no model was configured for
            # the category, or the configured one was unusable.
            if used_default:
                why = "no model is configured for that task"
            else:
                why = f"the model configured for that task ({assigned}) is unusable"
            if filtered:
                why += f", and {len(filtered)} model(s) were filtered out by the policy"
            return self._selection(
                model_id,
                classification,
                entry,
                candidates,
                filtered,
                f"{classification.reason()}, but {why}, so I used the default ({model_id})",
                is_default=True,
            )

        # Nothing usable was found. The default is the last resort, and the
        # selection says so plainly rather than pretending it was a match.
        return self._selection(
            self._config.default,
            classification,
            self._registry.get(self._config.default),
            candidates,
            filtered,
            (
                f"classified your request as {classification.category}, but no"
                f" usable model was configured for it, so I used the default"
                f" ({self._config.default})"
            ),
            is_default=True,
        )

    def _selection(
        self,
        model_id: str,
        classification: Classification,
        entry: ModelEntry | None,
        candidates: list[str],
        filtered: tuple[str, ...],
        reason: str,
        *,
        is_default: bool = False,
    ) -> Selection:
        """One selection, with the policy skips attached."""
        return Selection(
            model=model_id,
            category=classification.category,
            reason=reason,
            is_default=is_default,
            candidates=tuple(candidates),
            entry=entry,
            filtered=filtered,
        )

    def _select_override(
        self, override: str, classification: Classification
    ) -> Selection:
        """The owner's explicit choice."""
        entry = self._registry.get(override)
        if entry is None:
            raise ConfigError(
                f"no model named {override!r} is known",
                hint="run /models to see what is configured",
            )
        if not entry.is_available():
            raise ConfigError(
                f"the model {override!r} is unavailable",
                hint="check the model's availability, or pick another with /model",
            )
        return Selection(
            model=override,
            category=classification.category,
            reason=f"you asked for {override}, so I used it",
            is_default=False,
            candidates=(override,),
            entry=entry,
        )

    def _candidates(self, category: str, agent: str = "") -> list[str]:
        """The models to consider for a category, best first.

        The task-specific assignment comes first, then the agent's own
        preference, then the default, then any other model registered for
        the category.
        """
        assigned, is_default = self._config.model_for(category)
        candidates = [assigned]
        agent_default = self._config.agent_default(agent) if agent else ""
        if agent_default:
            candidates.append(agent_default)
        if is_default:
            # The default is the fallback; the category's own models are
            # better matches when one exists.
            candidates.extend(
                entry.id for entry in self._registry.for_category(category)
            )
        candidates.append(self._config.default)
        seen: set[str] = set()
        return [c for c in candidates if not (c in seen or seen.add(c))]

    def describe(self) -> list[str]:
        """The routing configuration, as lines for `/route`."""
        lines = [f"Default model: {self._config.default}"]
        if self._config.assignments:
            for category, model in sorted(self._config.assignments.items()):
                lines.append(f"  {category:<12} -> {model}")
        else:
            lines.append("  (no task-specific models configured)")
        if self._config.agent_defaults:
            for agent, model in sorted(self._config.agent_defaults.items()):
                lines.append(f"  agent {agent:<8} -> {model}")
        if self._config.policy_filter:
            for category, models in sorted(self._config.policy_filter.items()):
                lines.append(f"  filtered for {category or 'all'}: {', '.join(models)}")
        lines.append(f"Models known: {len(self._registry)}")
        return lines


__all__ = ["ModelRouter", "RoutingConfig", "Selection"]
