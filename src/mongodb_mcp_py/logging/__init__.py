"""Structured logging with secret redaction.

Two things matter here:

  1. AC-S08 — every tool invocation must emit a JSON log line with a stable set
     of attributes (tool_name, operation_type, duration_ms, success, ...).
  2. AC-S01 — *no* secret value may ever appear in the rendered log line, even
     if a developer fat-fingers an ``extra={"connection_string": ...}``.

We achieve (2) with a ``SecretRegistry`` populated at startup and consulted by
a structlog processor (``SecretRedactor``) that runs *before* the JSON renderer.
The registry is process-global but additions are append-only, which keeps it
race-free for the per-request session model in AC-S10.
"""

from mongodb_mcp_py.logging.events import EventID
from mongodb_mcp_py.logging.redaction import SecretRedactor, SecretRegistry
from mongodb_mcp_py.logging.setup import configure_logging

__all__ = [
    "EventID",
    "SecretRedactor",
    "SecretRegistry",
    "configure_logging",
]
