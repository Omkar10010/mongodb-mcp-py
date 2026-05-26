"""Concrete Tool definition (AC-F2).

A :class:`Tool` ties together what a registered MCP tool needs at every
invocation:

  * a stable ``name`` and an ``operation_type`` the registry already gated;
  * an ``input_model`` (Pydantic v2, ``extra='forbid'``) that validates the
    argument dict each time the tool runs — the AC-F2 "Pydantic validates
    all tool inputs" guarantee;
  * an ``fn`` implementation taking (session, validated_input).

Each tool module instantiates one ``Tool`` at import time and registers it
into a :class:`ToolRegistry` at startup. The runner sees a callable object
with the runner-facing :class:`RunnableTool` protocol satisfied for free.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from mongodb_mcp_py.session import Session


@dataclass(frozen=True)
class Tool:
    """A registered MCP tool.

    Frozen so the instance is hashable and can't be mutated post-registration.
    """

    name: str
    operation_type: str
    input_model: type[BaseModel]
    fn: Callable[[Session, BaseModel], Any]

    def __call__(self, session: Session, /, **kwargs: Any) -> Any:
        """Validate kwargs and dispatch to ``fn``.

        Pydantic's ``ValidationError`` propagates if validation fails — the
        runner catches it as a normal tool failure and emits ``tool.failed``
        with ``error_class='ValidationError'``.
        """
        validated = self.input_model.model_validate(kwargs)
        return self.fn(session, validated)
