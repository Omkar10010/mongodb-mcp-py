"""Elicitation confirmation helper (AC-S06).

MCP's elicitation feature lets a tool ask the connected client to prompt
the user mid-execution — useful for "are you sure?" confirmations on
destructive operations.

No v1 tool ships with destructive operations (AC-C1 + AC-S02 — the
registry refuses any ``operation_type`` outside ``{metadata, read}``), so
this helper is forward-looking infrastructure. When the first write tool
lands, it'll call :func:`request_confirmation` before performing its
side effect; today's helper:

  1. **Refuses unconditionally** — the safe default for v1. The bool
     contract is honored so a future write tool's ``if not
     request_confirmation(...): return`` short-circuits the same way it
     will when the wire-level elicit flow lands.
  2. **Emits ``tool.confirmation_required`` telemetry** with a reason
     distinguishing "client didn't advertise elicitation capability" from
     "elicitation supported but v1 doesn't ship destructive tools". The
     audit trail is real even though the helper itself is a stub.

The capability check is what makes AC-S06 sticky: a client that lacks
elicitation can't silently auto-confirm a destructive call because the
helper refuses up-front.
"""

from __future__ import annotations

from typing import Any

import structlog

from mongodb_mcp_py.logging.events import EventID


def _supports_elicitation(ctx: Any) -> bool:
    """Return True if the connected MCP client advertised elicitation.

    Duck-typed against FastMCP's Context shape (``ctx.session
    .client_capabilities.elicitation``). Any AttributeError or
    TypeError on the way down counts as "not supported" — defensive
    because the helper is called from tool bodies where a partially-
    constructed Context shouldn't be allowed to crash the tool.
    """
    try:
        return bool(ctx.session.client_capabilities.elicitation)
    except (AttributeError, TypeError):
        return False


def request_confirmation(
    ctx: Any,
    message: str,
    *,
    tool_name: str | None = None,
) -> bool:
    """Ask the user to confirm an operation.

    Returns ``True`` if the user confirmed, ``False`` otherwise (including
    when the client lacks elicitation capability or any error occurs).
    Always logs ``EventID.TOOL_CONFIRMATION_REQUIRED`` regardless of
    outcome so the audit trail captures every confirmation attempt.

    v1 note: this helper currently returns ``False`` unconditionally,
    even when the client supports elicitation. The wire-level
    ``ctx.elicit(...)`` call lands when the first destructive tool does;
    until then, the safe default of "refuse" preserves the AC-C1
    invariant against destructive operations even if a callsite forgets
    to check the return value.
    """
    log = structlog.get_logger("mongodb_mcp_py.security.elicitation")
    supports = _supports_elicitation(ctx)
    reason = (
        "no_elicitation_capability" if not supports else "v1_no_destructive_tools"
    )
    log.warning(
        EventID.TOOL_CONFIRMATION_REQUIRED,
        tool_name=tool_name,
        message=message,
        outcome="refused",
        reason=reason,
    )
    return False
