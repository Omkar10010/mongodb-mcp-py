"""structlog + OpenTelemetry configuration (AC-S08).

Two pipelines, intentionally side-by-side in one module so the JSON event
vocabulary (``EventID.*`` constants) and the OTel span names stay aligned —
both streams describe the same events.

JSON logs go to stderr — stdout is reserved for MCP JSON-RPC frames on the
stdio transport, and any non-protocol bytes there break Claude Desktop's
parser. Per-request context (``mcp_session_id``, ``auth_sub``, ``request_id``)
is propagated via ``structlog.contextvars`` — this is what makes AC-S10
isolation real: two concurrent requests get distinct context dicts and can't
bleed identifiers across each other.

Traces go to whatever OTLP collector ``OTEL_EXPORTER_OTLP_ENDPOINT`` points
at; if that's unset, the SDK still creates spans but no exporter is attached
(the right behavior for stdio dev where there's no collector to talk to).
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Literal

import structlog
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanProcessor

from mongodb_mcp_py.logging.events import EventID
from mongodb_mcp_py.logging.redaction import SecretRedactor, get_global_registry

LogLevel = Literal["debug", "info", "warning", "error"]

_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}


def configure_logging(level: LogLevel = "info") -> None:
    """Configure structlog and the stdlib logger to produce JSON.

    Idempotent — safe to call from tests as well as the main entry point.
    """
    # Configure the stdlib root so libraries that use it (PyMongo, uvicorn,
    # opentelemetry) also flow through our JSON renderer.
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stderr,
        level=_LEVELS[level],
        force=True,
    )

    redactor = SecretRedactor(get_global_registry())

    processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,   # AC-S10: per-request context
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
        redactor,                                  # AC-S01: must run BEFORE the renderer
        structlog.processors.JSONRenderer(sort_keys=True),
    ]

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(_LEVELS[level]),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=True,
    )

    structlog.get_logger(__name__).info(
        EventID.STARTUP_LOGGING_READY,
        level=level,
    )


_DEFAULT_SERVICE_NAME: str = "mongodb-mcp-py"


def configure_tracing(
    *,
    service_name: str | None = None,
    endpoint: str | None = None,
    span_processor: SpanProcessor | None = None,
) -> trace.Tracer:
    """Configure OpenTelemetry tracing and return a tracer.

    Resolution order:
      1. explicit keyword argument
      2. ``OTEL_SERVICE_NAME`` / ``OTEL_EXPORTER_OTLP_ENDPOINT`` env var
      3. default service name; no exporter (spans created but not exported)

    Tests inject ``span_processor`` (typically a ``SimpleSpanProcessor`` around
    an ``InMemorySpanExporter``) to capture emitted spans for assertions. When
    a processor is injected, the OTLP exporter is NOT also added — the test's
    intent is to isolate from network export.

    The tracer is obtained from the freshly-constructed provider rather than
    via ``trace.get_tracer(...)``. That matters because OTel's global
    ``set_tracer_provider`` is one-shot (subsequent calls log a warning and
    are ignored); returning a provider-bound tracer lets each call produce an
    independent tracer regardless of global state. Production callers still
    benefit from the global set so other modules can call
    ``trace.get_tracer(__name__)`` and get the configured pipeline.
    """
    resolved_name = (
        service_name
        or os.environ.get("OTEL_SERVICE_NAME")
        or _DEFAULT_SERVICE_NAME
    )
    resolved_endpoint = endpoint or os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")

    resource = Resource.create({"service.name": resolved_name})
    provider = TracerProvider(resource=resource)

    if span_processor is not None:
        provider.add_span_processor(span_processor)
    elif resolved_endpoint:
        # Imported lazily so test environments without the OTLP wheel don't
        # have to install it; in this project it's a hard dep so the import
        # always succeeds, but keeping it local makes the configure_tracing
        # surface unaware of the wire protocol.
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )

        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=resolved_endpoint))
        )

    trace.set_tracer_provider(provider)
    return provider.get_tracer(_DEFAULT_SERVICE_NAME)
