"""Per-request session scoping (AC-S10).

A ``Session`` is created at request entry and disposed at exit. It owns:

  * a per-session ``SecretRegistry`` seeded with the connection string, bound
    to the redactor for the session's duration via a contextvar — so two
    concurrent requests with different connection strings never see each
    other's secrets in their log lines;
  * a ``MongoClient`` whose lifecycle is tied to the session — by default,
    constructed lazily from the connection string and closed on ``__exit__``;
    callers may instead inject a pre-built client (e.g. an integration test
    pointing at a testcontainers Mongo), in which case Session does NOT close
    it (the caller owns lifecycle);
  * structlog contextvars (``request_id``, ``mcp_session_id``, ``auth_sub``)
    so every log line emitted inside the session carries those identifiers
    without any explicit threading by callers.

Construction:

  * Production: ``Session.from_settings(settings, ...)`` — pulls the
    connection string off the X.509-validated Settings.
  * Integration tests: ``Session(connection_string=..., mongo_client=...)``
    — explicit, bypasses Settings/AC-C2 so a testcontainers Mongo (without
    X.509) can be reached without loosening the production gate.

The session is sync-only and one-shot. Don't re-enter; don't share across
requests; don't use after ``__exit__``.
"""

from __future__ import annotations

import uuid
from contextlib import AbstractContextManager
from types import TracebackType
from typing import TYPE_CHECKING, Self

import structlog
from pymongo import MongoClient

from mongodb_mcp_py.atlas import AtlasClient
from mongodb_mcp_py.logging.redaction import SecretRegistry, bind_session_registry

if TYPE_CHECKING:
    from mongodb_mcp_py.config.settings import Settings


class Session(AbstractContextManager["Session"]):
    """Per-request scope. See module docstring for the lifecycle contract."""

    def __init__(
        self,
        *,
        connection_string: str,
        mongo_client: MongoClient | None = None,
        atlas_client: AtlasClient | None = None,
        atlas_client_id: str | None = None,
        atlas_client_secret: str | None = None,
        max_time_ms: int = 10_000,
        max_documents_per_query: int = 1_000,
        max_response_bytes: int = 1_048_576,
        request_id: str | None = None,
        mcp_session_id: str | None = None,
        auth_sub: str | None = None,
    ) -> None:
        self._connection_string = connection_string
        self._mongo_client = mongo_client
        # If the caller hands us a client, they own the lifecycle. If we have
        # to construct one ourselves (lazily), we close it on __exit__.
        self._owns_client = mongo_client is None
        # Same ownership model for Atlas: caller-supplied AtlasClient survives
        # the session; lazily-constructed ones get closed on __exit__.
        self._atlas_client = atlas_client
        self._atlas_client_id = atlas_client_id
        self._atlas_client_secret = atlas_client_secret
        self._owns_atlas = atlas_client is None
        # AC-S05 query-safety caps surfaced to tools. Production gets these
        # from Settings via from_settings; the explicit constructor uses
        # conservative defaults so test-paths don't have to thread them
        # through every fixture.
        self._max_time_ms = max_time_ms
        self._max_documents_per_query = max_documents_per_query
        self._max_response_bytes = max_response_bytes
        self._request_id = request_id or str(uuid.uuid4())
        self._mcp_session_id = mcp_session_id
        self._auth_sub = auth_sub
        self._secret_registry = SecretRegistry()
        self._registry_binding: AbstractContextManager[None] | None = None
        self._log_binding: AbstractContextManager[None] | None = None

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        mongo_client: MongoClient | None = None,
        atlas_client: AtlasClient | None = None,
        request_id: str | None = None,
        mcp_session_id: str | None = None,
        auth_sub: str | None = None,
    ) -> Self:
        """Production-path constructor: pulls the connection string and the
        query-safety caps off :class:`Settings`. Atlas credentials are
        optional in Settings; if either is unset, ``session.atlas`` raises
        on first access (the Atlas tools surface that as a tool failure).
        """
        atlas_secret = (
            settings.atlas_client_secret.get_secret_value()
            if settings.atlas_client_secret is not None
            else None
        )
        return cls(
            connection_string=settings.connection_string.get_secret_value(),
            mongo_client=mongo_client,
            atlas_client=atlas_client,
            atlas_client_id=settings.atlas_client_id,
            atlas_client_secret=atlas_secret,
            max_time_ms=settings.max_time_ms,
            max_documents_per_query=settings.max_documents_per_query,
            max_response_bytes=settings.max_response_bytes,
            request_id=request_id,
            mcp_session_id=mcp_session_id,
            auth_sub=auth_sub,
        )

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
    def max_time_ms(self) -> int:
        """AC-S05: per-query timeout cap, in milliseconds. Tools that issue
        ``find``/``aggregate``/``command`` calls pass this as ``maxTimeMS=``."""
        return self._max_time_ms

    @property
    def max_documents_per_query(self) -> int:
        """AC-S05: per-query document count cap. Tools enforce via cursor
        ``.limit(...)`` or explicit slicing."""
        return self._max_documents_per_query

    @property
    def max_response_bytes(self) -> int:
        """AC-S05: per-response byte cap. Tools enforce by accumulating the
        encoded output size and short-circuiting."""
        return self._max_response_bytes

    @property
    def secrets(self) -> SecretRegistry:
        """The per-session registry. Register per-request secrets (e.g. OAuth
        tokens) here; they're scrubbed from log output for the session's
        lifetime only."""
        return self._secret_registry

    @property
    def mongo(self) -> MongoClient:
        """Per-session MongoClient.

        If one was injected at construction time, returns it directly.
        Otherwise constructs one from ``connection_string`` on first access
        — lazy so a tool that never touches Mongo doesn't pay the connection
        cost.
        """
        if self._mongo_client is None:
            self._mongo_client = MongoClient(self._connection_string)
        return self._mongo_client

    @property
    def atlas(self) -> AtlasClient:
        """Per-session Atlas client (Phase 6).

        Lazy: only constructed if a tool actually reads it. Caller can also
        inject one via the constructor. Raises ``RuntimeError`` if Atlas
        credentials aren't configured — tools that need Atlas surface this
        as a tool failure with the actionable error message.
        """
        if self._atlas_client is not None:
            return self._atlas_client
        if not self._atlas_client_id or not self._atlas_client_secret:
            raise RuntimeError(
                "Atlas access requires MDB_MCP_ATLAS_CLIENT_ID and "
                "MDB_MCP_ATLAS_CLIENT_SECRET to be configured."
            )
        self._atlas_client = AtlasClient(
            client_id=self._atlas_client_id,
            client_secret=self._atlas_client_secret,
        )
        return self._atlas_client

    # ------------------------------------------------------------------ #
    # Context manager
    # ------------------------------------------------------------------ #
    def __enter__(self) -> Self:
        # Seed the per-session registry with the connection string so the
        # redactor scrubs it from any log line emitted inside the session.
        # Other per-request secrets (OAuth tokens etc.) get added on demand
        # via ``self.secrets.register(...)``.
        self._secret_registry.register(self._connection_string)
        # AC-S01: Atlas client_secret is a credential too. Register so the
        # redactor scrubs it from any log line emitted inside the session,
        # even if Atlas is never accessed (e.g. it ends up in a debug dump).
        if self._atlas_client_secret:
            self._secret_registry.register(self._atlas_client_secret)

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
        # Close the MongoClient first (if we own it) so its disconnect logs
        # still benefit from the per-request context and secret redaction.
        try:
            if self._owns_client and self._mongo_client is not None:
                self._mongo_client.close()
                self._mongo_client = None
            if self._owns_atlas and self._atlas_client is not None:
                self._atlas_client.close()
                self._atlas_client = None
        finally:
            if self._log_binding is not None:
                self._log_binding.__exit__(exc_type, exc, tb)
                self._log_binding = None
            if self._registry_binding is not None:
                self._registry_binding.__exit__(exc_type, exc, tb)
                self._registry_binding = None
