"""Per-request session scoping (AC-S10).

A ``Session`` is created at request entry and disposed at exit. It owns:

  * a per-session ``SecretRegistry`` seeded with the connection string, bound
    to the redactor for the session's duration via a contextvar — so two
    concurrent requests with different connection strings never see each
    other's secrets in their log lines;
  * a lazily-constructed ``MongoClient``, closed on ``__exit__`` — the
    per-request lifecycle the user story specifies (sync MongoClient, simple
    construct/close around each request);
  * structlog contextvars (``request_id``, ``mcp_session_id``, ``auth_sub``)
    so every log line emitted inside the session carries those identifiers
    without any explicit threading by callers.

The session is sync-only and one-shot. Don't re-enter; don't share across
requests; don't use after ``__exit__``.
"""

from __future__ import annotations

import uuid
from contextlib import AbstractContextManager
from types import TracebackType
from typing import Self

import structlog
from pymongo import MongoClient

from mongodb_mcp_py.config.settings import Settings
from mongodb_mcp_py.logging.redaction import SecretRegistry, bind_session_registry


class Session(AbstractContextManager["Session"]):
    """Per-request scope. See module docstring for the lifecycle contract."""

    def __init__(
        self,
        settings: Settings,
        *,
        request_id: str | None = None,
        mcp_session_id: str | None = None,
        auth_sub: str | None = None,
    ) -> None:
        self._settings = settings
        self._request_id = request_id or str(uuid.uuid4())
        self._mcp_session_id = mcp_session_id
        self._auth_sub = auth_sub
        self._secret_registry = SecretRegistry()
        self._mongo_client: MongoClient | None = None
        self._registry_binding: AbstractContextManager[None] | None = None
        self._log_binding: AbstractContextManager[None] | None = None

    # ------------------------------------------------------------------ #
    # Public surface
    # ------------------------------------------------------------------ #
    @property
    def request_id(self) -> str:
        return self._request_id

    @property
    def mcp_session_id(self) -> str | None:
        return self._mcp_session_id

    @property
    def auth_sub(self) -> str | None:
        return self._auth_sub

    @property
    def secrets(self) -> SecretRegistry:
        """The per-session registry. Register per-request secrets (e.g. OAuth
        tokens) here; they're scrubbed from log output for the session's
        lifetime only."""
        return self._secret_registry

    @property
    def mongo(self) -> MongoClient:
        """Per-session MongoClient, constructed on first access.

        Lazy so a tool call that never touches Mongo doesn't pay the
        connection cost. The client is closed in ``__exit__``.
        """
        if self._mongo_client is None:
            self._mongo_client = MongoClient(
                self._settings.connection_string.get_secret_value()
            )
        return self._mongo_client

    # ------------------------------------------------------------------ #
    # Context manager
    # ------------------------------------------------------------------ #
    def __enter__(self) -> Self:
        # Seed the per-session registry with the connection string so the
        # redactor scrubs it from any log line emitted inside the session.
        # Other per-request secrets (OAuth tokens etc.) get added on demand
        # via ``self.secrets.register(...)``.
        self._secret_registry.register(
            self._settings.connection_string.get_secret_value()
        )

        # Bind the redactor to this session's registry for the with-block.
        self._registry_binding = bind_session_registry(self._secret_registry)
        self._registry_binding.__enter__()

        # Bind per-request log context. None values omitted so JSON output
        # doesn't carry `auth_sub: null` keys before auth lands.
        ctx: dict[str, str] = {"request_id": self._request_id}
        if self._mcp_session_id is not None:
            ctx["mcp_session_id"] = self._mcp_session_id
        if self._auth_sub is not None:
            ctx["auth_sub"] = self._auth_sub
        self._log_binding = structlog.contextvars.bound_contextvars(**ctx)
        self._log_binding.__enter__()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        # Close the MongoClient first so its disconnect logs still benefit
        # from the per-request context and secret redaction.
        try:
            if self._mongo_client is not None:
                self._mongo_client.close()
                self._mongo_client = None
        finally:
            if self._log_binding is not None:
                self._log_binding.__exit__(exc_type, exc, tb)
                self._log_binding = None
            if self._registry_binding is not None:
                self._registry_binding.__exit__(exc_type, exc, tb)
                self._registry_binding = None
