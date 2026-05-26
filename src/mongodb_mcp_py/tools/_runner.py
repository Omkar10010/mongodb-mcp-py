"""Tool execution runner (AC-S05 runtime, AC-S08 per-tool wrapper).

Every tool invocation goes through ``run_tool``. The runner:

  * looks the tool up in a :class:`ToolRegistry` (caller's tool name → tool);
  * re-checks ``operation_type`` against ``ALLOWED_OPERATION_TYPES`` as
    defense-in-depth — the registry already gated registration, but a future
    code path that mutates the registry shouldn't be able to slip a
    forbidden tool past us;
  * opens an OpenTelemetry span named after the tool, carrying the AC-S08
    standard attributes (``tool_name``, ``operation_type``, ``request_id``,
    ``mcp_session_id``, ``auth_sub``);
  * emits ``tool.invoked`` before the call and ``tool.completed`` /
    ``tool.failed`` after, with ``duration_ms``, ``success``, and (on
    failure) ``error_class``;
  * wraps the return value through :func:`wrap_untrusted_data` so the
    caller can ship it directly back to the MCP client as text content.

Tools themselves remain responsible for applying ``maxTimeMS`` to any
``find``/``aggregate`` calls they issue (AC-S05). The runner can't enforce
that from outside; Phase 4 lands a ruff rule asserting the property.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

import structlog
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from mongodb_mcp_py.logging.events import EventID
from mongodb_mcp_py.logging.metrics import record_tool_duration
from mongodb_mcp_py.security import wrap_untrusted_data
from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._registry import (
    ALLOWED_OPERATION_TYPES,
    ForbiddenOperationTypeError,
    ToolRegistry,
)


@runtime_checkable
class RunnableTool(Protocol):
    """A registered tool that the runner knows how to invoke.

    Widens the registration-time :class:`Tool` protocol with a ``__call__``
    signature: tools receive the active :class:`Session` positionally,
    everything else as keyword args (matches how the validated Pydantic input
    model will unpack in Phase 4).
    """

    name: str
    operation_type: str

    def __call__(self, session: Session, /, **kwargs: Any) -> Any: ...


def run_tool(
    *,
    registry: ToolRegistry,
    session: Session,
    tool_name: str,
    args: Mapping[str, Any] | None = None,
    tracer: trace.Tracer | None = None,
) -> str:
    """Run a registered tool inside a span + log envelope.

    Args:
        registry: The :class:`ToolRegistry` to look the tool up in.
        session: The active per-request :class:`Session` to thread through.
        tool_name: The registered name of the tool to invoke.
        args: Keyword arguments to pass to the tool. ``None`` means no args.
        tracer: Optional injected tracer. Defaults to ``trace.get_tracer(...)``
            against the global provider — tests inject a tracer bound to an
            ``InMemorySpanExporter`` to capture spans deterministically.

    Returns:
        The tool's return value wrapped via :func:`wrap_untrusted_data` —
        ready to ship to the MCP client as text content.

    Raises:
        KeyError: if ``tool_name`` is not in the registry.
        ForbiddenOperationTypeError: if the tool's ``operation_type`` is not
            in :data:`ALLOWED_OPERATION_TYPES` (defense-in-depth).
        Exception: any exception the tool itself raises propagates after
            being recorded on the span and logged as ``tool.failed``.
    """
    kwargs = dict(args or {})
    tool: Any = registry.get(tool_name)

    if tool.operation_type not in ALLOWED_OPERATION_TYPES:
        raise ForbiddenOperationTypeError(
            f"Tool {tool.name!r} has operation_type={tool.operation_type!r}; "
            "registry invariant violated at runtime."
        )

    log = structlog.get_logger("mongodb_mcp_py.tools._runner")
    tracer = tracer or trace.get_tracer("mongodb_mcp_py.tools._runner")

    base_fields: dict[str, Any] = {
        "tool_name": tool.name,
        "operation_type": tool.operation_type,
        "request_id": session.request_id,
    }
    if session.mcp_session_id is not None:
        base_fields["mcp_session_id"] = session.mcp_session_id
    if session.auth_sub is not None:
        base_fields["auth_sub"] = session.auth_sub

    log.info(EventID.TOOL_INVOKED, **base_fields)
    started = time.perf_counter()

    with tracer.start_as_current_span(tool.name, attributes=base_fields) as span:
        try:
            result = tool(session, **kwargs)
        except Exception as exc:
            duration_ms = round((time.perf_counter() - started) * 1000, 3)
            span.set_attribute("duration_ms", duration_ms)
            span.set_attribute("error_class", type(exc).__name__)
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, str(exc)))
            record_tool_duration(
                tool.name, tool.operation_type, duration_ms / 1000.0,
                success=False,
            )
            log.exception(
                EventID.TOOL_FAILED,
                duration_ms=duration_ms,
                success=False,
                error_class=type(exc).__name__,
                **base_fields,
            )
            raise

        duration_ms = round((time.perf_counter() - started) * 1000, 3)
        span.set_attribute("duration_ms", duration_ms)
        record_tool_duration(
            tool.name, tool.operation_type, duration_ms / 1000.0,
            success=True,
        )
        log.info(
            EventID.TOOL_COMPLETED,
            duration_ms=duration_ms,
            success=True,
            **base_fields,
        )

    return wrap_untrusted_data(result)
