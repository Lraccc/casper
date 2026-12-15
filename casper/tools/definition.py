"""What a tool is.

A tool definition is the contract between the tool and the model: the name
and description the model reads, the JSON schema its arguments are checked
against, the risk class the permission gate decides by, and the scope the
tool is allowed to touch.

**The schema is validated at construction.** A malformed schema is a loud
failure, not a runtime surprise: the alternative is a model sending
arguments the tool cannot check, discovered halfway through a run.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..core.errors import ConfigError
from ..core.models import PermissionTier
from ..providers.events import ToolSchema

#: The JSON Schema keywords a tool's parameter schema may use. Anything else
#: is a typo that would silently weaken the check.
_ALLOWED_SCHEMA_KEYS = {
    "type",
    "properties",
    "required",
    "additionalProperties",
    "description",
    "items",
    "enum",
    "default",
    "minimum",
    "maximum",
    "minLength",
    "maxLength",
    "pattern",
}


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    """One tool: what it is called, what it takes, and what it may touch.

    * `name` — the tool's name. It is what the model writes and what the
      allowlist holds.
    * `description` — what the model is told the tool does. It is the only
      thing the model has to go on, so it says what the tool *does*, not what
      it is called.
    * `parameters` — the JSON schema of the arguments. Empty means the tool
      takes none.
    * `tier` — the risk class the permission gate decides by.
    * `scope` — the area the tool is restricted to. The gate does not read
      it; the tool itself enforces it.
    * `handler` — what actually runs. It takes the validated arguments and
      the directory its scope resolves to, and returns the tool's output
      text. A handler that reaches the network may be a coroutine function;
      the executor awaits it rather than blocking the event loop.
    * `target_detail` — how the tool names its target for the approval
      prompt: the exact query, the exact path. A tier that must name its
      target asks the owner what is about to happen, not which tool is
      about to happen. It is given the scope the tool will run in, so a
      prompt can say what will really happen — a file that is already
      there, for instance.
    """

    name: str
    description: str = ""
    parameters: dict[str, Any] = field(default_factory=dict)
    tier: PermissionTier = PermissionTier.SAFE
    scope: str = ""
    handler: Callable[[dict[str, Any], Path | None], Any] | None = None
    target_detail: Callable[[dict[str, Any], Path | None], str] | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ConfigError("a tool needs a name")
        if not _valid_name(self.name):
            raise ConfigError(
                f"the tool name {self.name!r} is not usable",
                hint="use letters, digits, underscores and dashes only",
            )
        _validate_schema(self.parameters, self.name)

    @property
    def schema(self) -> ToolSchema:
        """The schema the model is shown."""
        return ToolSchema(
            name=self.name,
            description=self.description,
            parameters=self.parameters,
        )

    def validate(self, arguments: dict[str, Any]) -> list[str]:
        """The problems with `arguments`, as sentences. Empty means valid.

        This is a check against the JSON Schema, not a full JSON Schema
        implementation: it covers what a tool needs — the required keys, the
        types, and the "no unexpected keys" rule.
        """
        return _validate_arguments(self.parameters, arguments, self.name)

    def summary(self) -> str:
        """One line for the owner."""
        return (
            f"{self.name:<14} {self.description or '(no description)'} "
            f"[{self.tier.value}] scope: {self.scope or 'none'}"
        )


def _valid_name(name: str) -> bool:
    """Whether a tool name is usable in a message and a file name."""
    return all(char.isalnum() or char in "_-" for char in name)


def _validate_schema(schema: dict[str, Any], tool: str) -> None:
    """Whether a parameter schema is well-formed."""
    if not isinstance(schema, dict):
        raise ConfigError(f"the schema of {tool!r} must be an object")
    if not schema:
        return
    unknown = set(schema) - _ALLOWED_SCHEMA_KEYS
    if unknown:
        raise ConfigError(
            f"the schema of {tool!r} has unknown key(s): {', '.join(sorted(unknown))}"
        )
    if "type" not in schema:
        raise ConfigError(f"the schema of {tool!r} must have a type")
    if schema["type"] != "object":
        raise ConfigError(
            f"the schema of {tool!r} must describe an object",
            hint="the arguments of a tool are always a set of named values",
        )
    properties = schema.get("properties", {})
    if not isinstance(properties, dict):
        raise ConfigError(f"the properties of {tool!r} must be an object")
    for name, spec in properties.items():
        if not isinstance(spec, dict):
            raise ConfigError(
                f"the property {name!r} of {tool!r} must be described by an object"
            )
    required = schema.get("required", [])
    if not isinstance(required, list) or not all(
        isinstance(name, str) for name in required
    ):
        raise ConfigError(f"the required list of {tool!r} must be a list of names")
    missing = [name for name in required if name not in properties]
    if missing:
        raise ConfigError(
            f"the schema of {tool!r} requires {', '.join(missing)},"
            " which it does not describe"
        )
    # A schema that cannot be serialised cannot be sent to the provider.
    try:
        json.dumps(schema)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"the schema of {tool!r} is not serialisable: {exc}")


_TYPE_CHECKS: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "number": (int, float),
    "integer": (int,),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
}


def _validate_arguments(
    schema: dict[str, Any], arguments: dict[str, Any], tool: str
) -> list[str]:
    """The problems with one set of arguments."""
    problems: list[str] = []
    if not isinstance(arguments, dict):
        return [f"the arguments of {tool} must be a set of named values"]

    properties = schema.get("properties", {})
    for name in schema.get("required", []):
        if name not in arguments:
            problems.append(f"the argument {name!r} is required")
    if schema.get("additionalProperties") is False:
        for name in arguments:
            if name not in properties:
                problems.append(f"the argument {name!r} is not accepted by {tool}")

    for name, value in arguments.items():
        spec = properties.get(name)
        if not isinstance(spec, dict):
            continue
        expected = spec.get("type")
        allowed = _TYPE_CHECKS.get(expected or "")
        if allowed is None:
            continue
        if expected == "number" and isinstance(value, bool):
            problems.append(f"the argument {name!r} must be a number")
            continue
        if not isinstance(value, allowed):
            problems.append(
                f"the argument {name!r} must be {expected},"
                f" not {type(value).__name__}"
            )
            continue
        if expected == "array" and isinstance(value, list):
            item_spec = spec.get("items")
            if isinstance(item_spec, dict):
                item_type = item_spec.get("type")
                item_allowed = _TYPE_CHECKS.get(item_type or "")
                if item_allowed and not all(
                    isinstance(item, item_allowed) for item in value
                ):
                    problems.append(
                        f"every item of {name!r} must be {item_type}"
                    )
    return problems


__all__ = ["ToolDefinition"]
