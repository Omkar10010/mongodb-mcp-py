"""Centralized log event identifiers (AC-S08).

Using an enum gives us:

  * grep-able event names — no typos drifting into prod queries
  * a single place to add an event without hunting through call sites
  * type-checking from callers (``log.info(EventID.TOOL_INVOKED, ...)``)

Naming convention: ``<domain>.<verb_past>``, all lowercase, dot-separated.
"""

from __future__ import annotations

from enum import StrEnum


class EventID(StrEnum):
    """Stable identifiers for structured log events."""

    # Lifecycle
    STARTUP_CONFIG_LOADED = "startup.config_loaded"
    STARTUP_LOGGING_READY = "startup.logging_ready"
    STARTUP_TRANSPORT_READY = "startup.transport_ready"
    SHUTDOWN_INITIATED = "shutdown.initiated"

    # Tool execution (AC-S08)
    TOOL_INVOKED = "tool.invoked"
    TOOL_COMPLETED = "tool.completed"
    TOOL_FAILED = "tool.failed"
    TOOL_CONFIRMATION_REQUIRED = "tool.confirmation_required"  # AC-S06

    # Auth (AC-S07)
    AUTH_TOKEN_ACCEPTED = "auth.token_accepted"
    AUTH_TOKEN_REJECTED = "auth.token_rejected"
    AUTH_SCOPE_INSUFFICIENT = "auth.scope_insufficient"
    AUTH_JWKS_FETCHED = "auth.jwks_fetched"
    AUTH_JWKS_FETCH_FAILED = "auth.jwks_fetch_failed"

    # Session (AC-S10)
    SESSION_CREATED = "session.created"
    SESSION_CLOSED = "session.closed"

    # MongoDB
    MONGO_CONNECTED = "mongo.connected"
    MONGO_PING_OK = "mongo.ping_ok"
    MONGO_PING_FAILED = "mongo.ping_failed"

    # Atlas
    ATLAS_REQUEST_SENT = "atlas.request_sent"
    ATLAS_REQUEST_FAILED = "atlas.request_failed"
