"""Entry point for `python -m mongodb_mcp_py` and the console script.

Loads settings (validating AC-C2 + AC-S07 startup gates), configures
logging + tracing, builds the tool registry and the FastMCP transport
server, then hands the process to ``server.run(transport=...)`` — which
blocks until the transport shuts down.

Any configuration error surfaces before any tool can run.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from mongodb_mcp_py.config.settings import Settings, SettingsError
from mongodb_mcp_py.logging.events import EventID
from mongodb_mcp_py.logging.setup import configure_logging, configure_tracing
from mongodb_mcp_py.tools._default_registry import build_default_registry
from mongodb_mcp_py.transport import build_fastmcp_server

if TYPE_CHECKING:
    from fastmcp import FastMCP


def _run_server(server: FastMCP, settings: Settings) -> None:
    """Indirection so tests can stub the blocking ``server.run`` call.

    For ``http`` transport, forwards the configured host/port — without this,
    FastMCP ignores ``MDB_MCP_HTTP_HOST`` / ``MDB_MCP_HTTP_PORT`` and binds to
    its built-in default (port 8000).
    """
    if settings.transport == "http":
        server.run(
            transport="http",
            host=settings.http_host,
            port=settings.http_port,
        )
    else:
        server.run(transport=settings.transport)


def main() -> int:
    """Console entry point. Returns a POSIX exit code."""
    try:
        settings = Settings()  # type: ignore[call-arg]  # pydantic-settings reads env
    except SettingsError as exc:
        # Print to stderr ONLY — do not log, because logging hasn't been
        # configured yet and we don't want raw secrets in a fallback handler.
        print(f"FATAL: configuration error: {exc}", file=sys.stderr)
        return 2

    configure_logging(level=settings.log_level)
    tracer = configure_tracing()

    import structlog
    log = structlog.get_logger(__name__)

    with tracer.start_as_current_span(EventID.STARTUP_CONFIG_LOADED) as span:
        span.set_attribute("transport", settings.transport)
        span.set_attribute("oauth_configured", bool(settings.oauth_issuer))
        span.set_attribute("atlas_configured", bool(settings.atlas_client_id))
        if settings.transport == "http":
            span.set_attribute("http_host", settings.http_host)
        log.info(
            EventID.STARTUP_CONFIG_LOADED,
            transport=settings.transport,
            http_host=settings.http_host if settings.transport == "http" else None,
            oauth_configured=bool(settings.oauth_issuer),
            atlas_configured=bool(settings.atlas_client_id),
        )

    registry = build_default_registry()
    server = build_fastmcp_server(settings, registry)
    log.info(
        EventID.STARTUP_TRANSPORT_READY,
        transport=settings.transport,
        tool_count=len(registry),
    )

    # Blocks until the transport shuts down. _run_server is an indirection
    # so tests can stub it.
    _run_server(server, settings)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
