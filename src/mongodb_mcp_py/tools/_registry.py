"""Tool registration guard (AC-S02 + AC-C1 runtime side).

This module is the single runtime point where two acceptance criteria are
enforced together:

  * **AC-S02 (Privilege Escalation via Scope Creep):** the build ships only
    tools whose ``operation_type`` is ``"read"`` or ``"metadata"``.
  * **AC-C1 (No destructive code paths):** belt-and-braces with the CI grep
    gate in ``scripts/check_no_destructive.sh``. The grep catches forbidden
    *patterns* in source; this guard catches forbidden *declarations* at
    registration time. Either alone catches most regressions; both together
    catch all of them.

Forbidden operation types are spelled out (not just "not allowed") so the
rejection message can name them and the constant is grep-able.

Phase 4 wires this registry into the FastMCP layer; the class is standalone
so the guard can be tested before any tool actually exists.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Final, Protocol, runtime_checkable

ALLOWED_OPERATION_TYPES: Final[frozenset[str]] = frozenset({"metadata", "read"})

# Spelled out so the error message can name them — and so a future reader
# grepping for "delete" finds the policy, not just the grep gate script.
FORBIDDEN_OPERATION_TYPES: Final[frozenset[str]] = frozenset(
    {"create", "update", "delete", "connect"}
)


@runtime_checkable
class Tool(Protocol):
    """Minimum surface a registered tool must expose at registration time.

    The full callable shape lands in Phase 4 when tool functions start
    existing; the guard only needs ``name`` and ``operation_type`` to do its
    job, so the protocol stays narrow.
    """

    name: str
    operation_type: str


class ToolRegistrationError(ValueError):
    """Base class for any registry rejection."""


class ForbiddenOperationTypeError(ToolRegistrationError):
    """Raised when a tool's ``operation_type`` isn't allowed by this build."""


class DuplicateToolError(ToolRegistrationError):
    """Raised when a tool name is already in the registry."""


class ToolRegistry:
    """Holds the set of registered tools and refuses forbidden ones.

    Construct one per process at startup. Tests construct fresh instances per
    case rather than sharing a global, which keeps assertions about
    "registered N tools" deterministic.
    """

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        """Validate ``tool`` and add it to the registry.

        Raises:
            ForbiddenOperationTypeError: if ``tool.operation_type`` is in the
                forbidden set, or is any value other than the allowed set.
            DuplicateToolError: if ``tool.name`` is already registered.
        """
        op = tool.operation_type
        if op in FORBIDDEN_OPERATION_TYPES:
            raise ForbiddenOperationTypeError(
                f"Tool {tool.name!r} declares operation_type={op!r}, which is "
                f"forbidden by AC-S02 and AC-C1 in this build "
                f"(no {sorted(FORBIDDEN_OPERATION_TYPES)} tools ship in v1)."
            )
        if op not in ALLOWED_OPERATION_TYPES:
            raise ForbiddenOperationTypeError(
                f"Tool {tool.name!r} declares operation_type={op!r}; only "
                f"{sorted(ALLOWED_OPERATION_TYPES)} are allowed."
            )
        if tool.name in self._tools:
            raise DuplicateToolError(
                f"Tool {tool.name!r} is already registered."
            )
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        if name not in self._tools:
            raise KeyError(f"No tool registered with name {name!r}")
        return self._tools[name]

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self._tools

    def __iter__(self) -> Iterator[Tool]:
        return iter(self._tools.values())

    def __len__(self) -> int:
        return len(self._tools)
