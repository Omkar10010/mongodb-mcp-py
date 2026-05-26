"""Entry point for `python -m mongodb_mcp_py` and the console script.

Intentionally thin — it loads settings (which validates AC-C2 + AC-S07 startup
guards), configures logging, then hands off to the server bootstrap. Any
configuration error must surface here, before any tool can run.
"""

from __future__ import annotations

import sys

from mongodb_mcp_py.config.settings import Settings, SettingsError
from mongodb_mcp_py.logging.events import EventID
from mongodb_mcp_py.logging.setup import configure_logging, configure_tracing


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

    log.warning("server.not_yet_implemented",
                message="Phase 2 boot path. Tool/transport wiring lands in phase 3+.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
