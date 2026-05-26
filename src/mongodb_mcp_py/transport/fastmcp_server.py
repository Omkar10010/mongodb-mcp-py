"""FastMCP transport bridge (Phase 7).

Wraps our :class:`Tool` instances as FastMCP-introspectable callables and
registers them with a :class:`fastmcp.FastMCP` server. The function-signature
trick is what makes FastMCP derive the right MCP-side JSON schema for each
tool without us hand-writing one — Pydantic's ``model_fields`` already has
the type info; we translate it into ``inspect.Parameter`` objects FastMCP
introspects.

Per-call lifecycle (AC-S10): every tool invocation opens a fresh Session
via :meth:`Session.from_settings`, runs through :func:`run_tool` (so the
AC-S08 span + log envelope and AC-S03 untrusted-data wrapping both fire),
and disposes the Session on exit. Two concurrent MCP requests therefore
get isolated MongoClient lifecycles, request_ids, and SecretRegistries.

OAuth/JWKS wiring lands in Slice 2; this slice serves stdio without auth.
"""

from __future__ import annotations

import inspect
from typing import Any

from fastmcp import FastMCP
from fastmcp.tools.base import Tool as FastMCPTool
from pydantic import BaseModel
from pydantic.fields import PydanticUndefined

from mongodb_mcp_py.config.settings import Settings
from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools import ToolRegistry, run_tool
from mongodb_mcp_py.tools._tool import Tool


def _params_from_input_model(
    input_model: type[BaseModel],
) -> list[inspect.Parameter]:
    """Translate Pydantic v2 model fields into ``inspect.Parameter`` list.

    Required fields get ``Parameter.empty`` as default; optional fields
    carry their declared default (or a fresh call of ``default_factory``
    if that's what the model uses).
    """
    parameters: list[inspect.Parameter] = []
    for name, field in input_model.model_fields.items():
        annotation: Any = field.annotation if field.annotation is not None else Any
        if field.is_required():
            default: Any = inspect.Parameter.empty
        elif field.default is not PydanticUndefined:
            default = field.default
        elif field.default_factory is not None:
            default = field.default_factory()
        else:
            default = inspect.Parameter.empty
        parameters.append(
            inspect.Parameter(
                name,
                kind=inspect.Parameter.KEYWORD_ONLY,
                default=default,
                annotation=annotation,
            )
        )
    return parameters


def _build_callable(
    our_tool: Tool, settings: Settings, registry: ToolRegistry,
) -> Any:
    """Wrap one :class:`Tool` as a FastMCP-introspectable callable.

    Returns a sync function whose declared signature mirrors the tool's
    Pydantic input model. FastMCP will pick that up and produce a faithful
    MCP-side JSON schema for the tool's inputs.

    Both ``__signature__`` and ``__annotations__`` are populated:
    ``inspect.signature`` reads ``__signature__``, but
    ``typing.get_type_hints`` (which Pydantic / FastMCP use to build the
    JSON schema) reads ``__annotations__`` directly. Setting only one is
    a quiet way to make FastMCP fail with a ``KeyError`` on the first
    field name.
    """
    parameters = _params_from_input_model(our_tool.input_model)
    signature = inspect.Signature(
        parameters=parameters, return_annotation=str,
    )
    annotations: dict[str, Any] = {
        p.name: p.annotation
        for p in parameters
        if p.annotation is not inspect.Parameter.empty
    }
    annotations["return"] = str

    def _call(**kwargs: Any) -> str:
        with Session.from_settings(settings) as session:
            return run_tool(
                registry=registry,
                session=session,
                tool_name=our_tool.name,
                args=kwargs,
            )

    # Python identifiers can't include '-', and FastMCP reads __name__ as a
    # fallback if no explicit name is passed. We pass an explicit MCP-side
    # name via from_function below, so the underscore form is only seen by
    # Python internals (tracebacks, repr).
    _call.__name__ = our_tool.name.replace("-", "_")
    _call.__doc__ = (
        our_tool.input_model.__doc__ or f"MCP tool: {our_tool.name}"
    )
    _call.__signature__ = signature  # type: ignore[attr-defined]
    _call.__annotations__ = annotations
    return _call


def build_fastmcp_server(
    settings: Settings,
    registry: ToolRegistry,
    *,
    name: str = "mongodb-mcp-py",
) -> FastMCP:
    """Build a FastMCP server with every tool from ``registry`` wired up."""
    server: FastMCP = FastMCP(name)
    for our_tool in registry:
        callable_fn = _build_callable(our_tool, settings, registry)
        mcp_tool = FastMCPTool.from_function(callable_fn, name=our_tool.name)
        server.add_tool(mcp_tool)
    return server
