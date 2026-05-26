"""OpenTelemetry tracing tests (AC-S08, Phase 2).

Covers ``configure_tracing`` in isolation (resolution order, exporter wiring,
span attribute round-trip) and the startup-span emitted by ``__main__.main``.
Tests inject ``SimpleSpanProcessor(InMemorySpanExporter())`` so spans are
captured without exporting anywhere — no collector, no network.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock

import pytest
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from mongodb_mcp_py.logging.setup import configure_tracing

pytestmark = [pytest.mark.unit, pytest.mark.security]


@pytest.fixture
def memory_exporter() -> Iterator[InMemorySpanExporter]:
    """Fresh in-memory span exporter per test, cleared on teardown."""
    exporter = InMemorySpanExporter()
    yield exporter
    exporter.clear()


# --------------------------------------------------------------------------- #
# configure_tracing — direct unit tests
# --------------------------------------------------------------------------- #
class TestConfigureTracing:
    def test_returns_tracer_that_emits_spans(
        self, memory_exporter: InMemorySpanExporter,
    ) -> None:
        tracer = configure_tracing(
            span_processor=SimpleSpanProcessor(memory_exporter),
        )
        with tracer.start_as_current_span("tracing.smoke"):
            pass
        spans = memory_exporter.get_finished_spans()
        assert len(spans) == 1
        assert spans[0].name == "tracing.smoke"

    def test_explicit_service_name_wins_over_env(
        self,
        memory_exporter: InMemorySpanExporter,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("OTEL_SERVICE_NAME", "from-env")
        tracer = configure_tracing(
            service_name="explicit-name",
            span_processor=SimpleSpanProcessor(memory_exporter),
        )
        with tracer.start_as_current_span("x"):
            pass
        attrs = memory_exporter.get_finished_spans()[0].resource.attributes
        assert attrs["service.name"] == "explicit-name"

    def test_service_name_falls_back_to_env_var(
        self,
        memory_exporter: InMemorySpanExporter,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("OTEL_SERVICE_NAME", "from-env")
        tracer = configure_tracing(
            span_processor=SimpleSpanProcessor(memory_exporter),
        )
        with tracer.start_as_current_span("x"):
            pass
        attrs = memory_exporter.get_finished_spans()[0].resource.attributes
        assert attrs["service.name"] == "from-env"

    def test_default_service_name_when_arg_and_env_unset(
        self,
        memory_exporter: InMemorySpanExporter,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("OTEL_SERVICE_NAME", raising=False)
        tracer = configure_tracing(
            span_processor=SimpleSpanProcessor(memory_exporter),
        )
        with tracer.start_as_current_span("x"):
            pass
        attrs = memory_exporter.get_finished_spans()[0].resource.attributes
        assert attrs["service.name"] == "mongodb-mcp-py"

    def test_span_attributes_round_trip(
        self, memory_exporter: InMemorySpanExporter,
    ) -> None:
        tracer = configure_tracing(
            span_processor=SimpleSpanProcessor(memory_exporter),
        )
        with tracer.start_as_current_span("attr.test") as span:
            span.set_attribute("transport", "stdio")
            span.set_attribute("oauth_configured", False)
            span.set_attribute("retries", 3)
        attrs = memory_exporter.get_finished_spans()[0].attributes
        assert attrs["transport"] == "stdio"
        assert attrs["oauth_configured"] is False
        assert attrs["retries"] == 3

    def test_endpoint_from_env_var_drives_otlp_exporter(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """OTEL_EXPORTER_OTLP_ENDPOINT must reach the OTLP exporter ctor."""
        captured: dict[str, Any] = {}

        def fake_exporter(*_args: Any, **kwargs: Any) -> MagicMock:
            captured.update(kwargs)
            return MagicMock()

        monkeypatch.setenv(
            "OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector.example:4318"
        )
        monkeypatch.setattr(
            "opentelemetry.exporter.otlp.proto.http.trace_exporter.OTLPSpanExporter",
            fake_exporter,
        )
        configure_tracing()
        assert captured.get("endpoint") == "http://collector.example:4318"

    def test_explicit_endpoint_arg_wins_over_env(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        captured: dict[str, Any] = {}

        def fake_exporter(*_args: Any, **kwargs: Any) -> MagicMock:
            captured.update(kwargs)
            return MagicMock()

        monkeypatch.setenv(
            "OTEL_EXPORTER_OTLP_ENDPOINT", "http://from-env:4318"
        )
        monkeypatch.setattr(
            "opentelemetry.exporter.otlp.proto.http.trace_exporter.OTLPSpanExporter",
            fake_exporter,
        )
        configure_tracing(endpoint="http://explicit:9999")
        assert captured.get("endpoint") == "http://explicit:9999"

    def test_no_endpoint_no_processor_does_not_crash(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Stdio dev mode: no collector wired, spans are dropped silently."""
        monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
        tracer = configure_tracing()
        with tracer.start_as_current_span("x"):
            pass


# --------------------------------------------------------------------------- #
# __main__ — startup span integration
# --------------------------------------------------------------------------- #
class TestStartupSpan:
    @staticmethod
    def _inject_in_memory_exporter(
        monkeypatch: pytest.MonkeyPatch,
        exporter: InMemorySpanExporter,
    ) -> None:
        """Replace __main__'s ``configure_tracing`` so the test owns the processor."""
        from mongodb_mcp_py import __main__ as main_module
        from mongodb_mcp_py.logging import setup as setup_module

        original = setup_module.configure_tracing

        def patched(**kwargs: Any) -> Any:
            kwargs.setdefault("span_processor", SimpleSpanProcessor(exporter))
            return original(**kwargs)

        monkeypatch.setattr(main_module, "configure_tracing", patched)

    @staticmethod
    def _stub_run_server(monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace __main__'s ``_run_server`` with a no-op so main() returns
        immediately instead of blocking on the FastMCP transport."""
        from mongodb_mcp_py import __main__ as main_module

        monkeypatch.setattr(
            main_module, "_run_server", lambda server, transport: None,
        )

    def test_main_emits_startup_span_for_stdio_transport(
        self,
        clean_env: None,
        valid_x509_uri: str,
        memory_exporter: InMemorySpanExporter,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from mongodb_mcp_py.__main__ import main

        monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
        monkeypatch.setenv("MDB_MCP_TRANSPORT", "stdio")
        self._inject_in_memory_exporter(monkeypatch, memory_exporter)
        self._stub_run_server(monkeypatch)

        assert main() == 0

        startup = next(
            (
                s for s in memory_exporter.get_finished_spans()
                if s.name == "startup.config_loaded"
            ),
            None,
        )
        assert startup is not None, (
            f"no startup span; got {[s.name for s in memory_exporter.get_finished_spans()]}"
        )
        assert startup.attributes["transport"] == "stdio"
        assert startup.attributes["oauth_configured"] is False
        assert startup.attributes["atlas_configured"] is False
        # http_host is conditional — must NOT appear for stdio transport
        assert "http_host" not in startup.attributes

    def test_main_records_http_host_when_transport_is_http(
        self,
        clean_env: None,
        valid_x509_uri: str,
        memory_exporter: InMemorySpanExporter,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from mongodb_mcp_py.__main__ import main

        monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
        monkeypatch.setenv("MDB_MCP_TRANSPORT", "http")
        monkeypatch.setenv("MDB_MCP_HTTP_HOST", "127.0.0.1")
        self._inject_in_memory_exporter(monkeypatch, memory_exporter)
        self._stub_run_server(monkeypatch)

        assert main() == 0

        startup = next(
            (
                s for s in memory_exporter.get_finished_spans()
                if s.name == "startup.config_loaded"
            ),
            None,
        )
        assert startup is not None
        assert startup.attributes["transport"] == "http"
        assert startup.attributes["http_host"] == "127.0.0.1"

    def test_main_records_oauth_and_atlas_flags(
        self,
        clean_env: None,
        valid_x509_uri: str,
        memory_exporter: InMemorySpanExporter,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from mongodb_mcp_py.__main__ import main

        monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
        monkeypatch.setenv("MDB_MCP_TRANSPORT", "http")
        monkeypatch.setenv("MDB_MCP_HTTP_HOST", "0.0.0.0")  # noqa: S104
        monkeypatch.setenv("MDB_MCP_OAUTH_ISSUER", "https://login.example.com")
        monkeypatch.setenv("MDB_MCP_OAUTH_AUDIENCE", "mongodb-mcp")
        monkeypatch.setenv("MDB_MCP_ATLAS_CLIENT_ID", "client-123")
        monkeypatch.setenv("MDB_MCP_ATLAS_CLIENT_SECRET", "shh-supersecret-value")
        self._inject_in_memory_exporter(monkeypatch, memory_exporter)
        self._stub_run_server(monkeypatch)

        assert main() == 0

        startup = next(
            (
                s for s in memory_exporter.get_finished_spans()
                if s.name == "startup.config_loaded"
            ),
            None,
        )
        assert startup is not None
        assert startup.attributes["oauth_configured"] is True
        assert startup.attributes["atlas_configured"] is True
