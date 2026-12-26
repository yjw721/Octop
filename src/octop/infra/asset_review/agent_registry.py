"""Runtime registry for configurable Asset Review agents.

The registry contains executable handlers supplied by application composition.
Business-specific workflow topology and parameters remain external configuration.
"""
from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable


NodeHandler = Callable[[Mapping[str, Any]], Awaitable[Mapping[str, Any]]]


_AGENT_TYPE_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{1,127}$")


@dataclass(frozen=True)
class AgentDefinition:
    agent_type: str
    handler: NodeHandler = field(compare=False, repr=False)
    version: str = "1"
    display_name: str = ""
    description: str = ""
    input_schema: Mapping[str, Any] = field(default_factory=dict)
    output_schema: Mapping[str, Any] = field(default_factory=dict)
    enabled: bool = True


class AgentRegistry(Mapping[str, NodeHandler]):
    """Read-only Mapping view over registered handlers, with controlled mutation."""

    def __init__(self) -> None:
        self._definitions: dict[str, AgentDefinition] = {}

    def register(self, definition: AgentDefinition, *, replace: bool = False) -> None:
        agent_type = definition.agent_type.strip()
        if not _AGENT_TYPE_PATTERN.fullmatch(agent_type):
            raise ValueError("agent_type must be a lowercase identifier")
        if not definition.version.strip():
            raise ValueError("agent version is required")
        if not callable(definition.handler):
            raise ValueError("agent handler must be callable")
        if not definition.enabled:
            raise ValueError("disabled agent definitions cannot be registered")
        if agent_type in self._definitions and not replace:
            raise ValueError(f"agent type {agent_type!r} is already registered")
        self._definitions[agent_type] = AgentDefinition(
            agent_type=agent_type,
            handler=definition.handler,
            version=definition.version.strip(),
            display_name=definition.display_name.strip(),
            description=definition.description.strip(),
            input_schema=dict(definition.input_schema),
            output_schema=dict(definition.output_schema),
            enabled=True,
        )

    def unregister(self, agent_type: str) -> None:
        if agent_type not in self._definitions:
            raise KeyError(agent_type)
        self._definitions.pop(agent_type)

    def definition(self, agent_type: str) -> AgentDefinition:
        try:
            return self._definitions[agent_type]
        except KeyError as exc:
            raise KeyError(f"agent type {agent_type!r} is not registered") from exc

    def metadata(self) -> list[dict[str, Any]]:
        return [
            {
                "agent_type": item.agent_type,
                "version": item.version,
                "display_name": item.display_name,
                "description": item.description,
                "input_schema": dict(item.input_schema),
                "output_schema": dict(item.output_schema),
                "enabled": item.enabled,
            }
            for item in sorted(self._definitions.values(), key=lambda value: value.agent_type)
        ]

    def __getitem__(self, key: str) -> NodeHandler:
        return self.definition(key).handler

    def __iter__(self) -> Iterator[str]:
        return iter(self._definitions)

    def __len__(self) -> int:
        return len(self._definitions)
