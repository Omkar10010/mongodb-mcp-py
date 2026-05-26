"""Tool runner tests (AC-S05 runtime, AC-S08 per-tool wrapper, Phase 3)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest
import structlog
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import StatusCode

from mongodb_mcp_py.config.settings import Settings
from mongodb_mcp_py.logging.setup import configure_tracing
from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._registry import (
    ForbiddenOperationTypeError,
    ToolRegistry,
)
from mongodb_mcp_py.tools._runner import run_tool

pytestmark = [pytest.mark.unit, pytest.mark.security]


@dataclass
class _FakeTool:
    """Test stand-in: dataclass with name/op_type and a swappable impl."""

    name: str
    operation_type: str
    impl: Callable[..., Any]

    def __call__(self, session: Session, /, **kwargs: Any) -> Any:
        return self.impl(session, **kwargs)


@pytest.fixture
def memory_exporter() -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    yield exporter
    exporter.clear()


@pytest.fixture
def tracer(memory_exporter: InMemorySpanExporter) -> Any:
    """Local tracer wired to an in-memory exporter — bypasses the global."""
    return configure_tracing(span_processor=SimpleSpanProcessor(memory_exporter))


@pytest.fixture
def session(settings: Settings) -> Iterator[Session]:
    with Session.from_settings(settings, request_id="req-test") as s:
        yield s


def _register(registry: ToolRegistry, **kw: Any) -> _FakeTool:
    tool = _FakeTool(**kw)
    registry.register(tool)
    return tool


# --------------------------------------------------------------------------- #
# Happy path: tool gets session + kwargs, output is wrapped
# --------------------------------------------------------------------------- #
class TestHappyPath:
    def test_tool_receives_session_and_kwargs(
        self, tracer: Any, session: Session,
    ) -> None:
        captured: dict[str, Any] = {}

        def impl(received_session: Session, **kw: Any) -> str:
            captured["session"] = received_session
            captured["kwargs"] = kw
            return "ok"

        registry = ToolRegistry()
        _register(registry, name="echo", operation_type="read", impl=impl)
        run_tool(
            registry=registry,
            session=session,
            tool_name="echo",
            args={"limit": 10, "filter": {"x": 1}},
            tracer=tracer,
        )
        assert captured["session"] is session
        assert captured["kwargs"] == {"limit": 10, "filter": {"x": 1}}

    def test_return_value_is_wrapped(
        self, tracer: Any, session: Session,
    ) -> None:
        registry = ToolRegistry()
        _register(
            registry, name="hello",
            operation_type="read",
            impl=lambda s, **kw: {"greeting": "hi"},
        )
        out = run_tool(
            registry=registry, session=session, tool_name="hello", tracer=tracer
        )
        assert isinstance(out, str)
        assert "<UNTRUSTED_DATA_" in out
        assert "</UNTRUSTED_DATA_" in out
        # The serialized payload should be present.
        assert '"greeting"' in out and '"hi"' in out

    def test_no_args_works(self, tracer: Any, session: Session) -> None:
        registry = ToolRegistry()
        _register(
            registry, name="noop", operation_type="metadata",
            impl=lambda s, **kw: "done",
        )
        out = run_tool(
            registry=registry, session=session, tool_name="noop", tracer=tracer
        )
        assert "done" in out


# --------------------------------------------------------------------------- #
# Standard log fields (AC-S08)
# --------------------------------------------------------------------------- #
class TestStandardLogFields:
    def test_emits_invoked_and_completed_events(
        self, tracer: Any, session: Session,
    ) -> None:
        registry = ToolRegistry()
        _register(
            registry, name="x", operation_type="read",
            impl=lambda s, **kw: "ok",
        )
        with structlog.testing.capture_logs() as logs:
            run_tool(
                registry=registry, session=session, tool_name="x", tracer=tracer
            )
        events = [entry["event"] for entry in logs]
        assert "tool.invoked" in events
        assert "tool.completed" in events

    def test_completed_log_carries_standard_fields(
        self, tracer: Any, session: Session,
    ) -> None:
        registry = ToolRegistry()
        _register(
            registry, name="x", operation_type="read",
            impl=lambda s, **kw: "ok",
        )
        with structlog.testing.capture_logs() as logs:
            run_tool(
                registry=registry, session=session, tool_name="x", tracer=tracer
            )
        completed = next(e for e in logs if e["event"] == "tool.completed")
        assert completed["tool_name"] == "x"
        assert completed["operation_type"] == "read"
        assert completed["request_id"] == "req-test"
        assert completed["success"] is True
        assert isinstance(completed["duration_ms"], float)
        assert completed["duration_ms"] >= 0

    def test_session_identifiers_propagate(
        self, tracer: Any, settings: Settings,
    ) -> None:
        registry = ToolRegistry()
        _register(
            registry, name="x", operation_type="read",
            impl=lambda s, **kw: None,
        )
        with Session.from_settings(
            settings,
            request_id="r-1",
            mcp_session_id="mcp-99",
            auth_sub="user@example.com",
        ) as s:
            with structlog.testing.capture_logs() as logs:
                run_tool(
                    registry=registry, session=s, tool_name="x", tracer=tracer
                )
        completed = next(e for e in logs if e["event"] == "tool.completed")
        assert completed["mcp_session_id"] == "mcp-99"
        assert completed["auth_sub"] == "user@example.com"

    def test_optional_ids_omitted_when_not_set(
        self, tracer: Any, session: Session,
    ) -> None:
        """request_id always present; mcp_session_id and auth_sub omitted."""
        registry = ToolRegistry()
        _register(
            registry, name="x", operation_type="read",
            impl=lambda s, **kw: None,
        )
        with structlog.testing.capture_logs() as logs:
            run_tool(
                registry=registry, session=session, tool_name="x", tracer=tracer
            )
        completed = next(e for e in logs if e["event"] == "tool.completed")
        assert "request_id" in completed
        assert "mcp_session_id" not in completed
        assert "auth_sub" not in completed


# --------------------------------------------------------------------------- #
# Failure path
# --------------------------------------------------------------------------- #
class TestFailurePath:
    def test_re_raises_tool_exceptions(
        self, tracer: Any, session: Session,
    ) -> None:
        def boom(s: Session, **kw: Any) -> Any:
            raise ZeroDivisionError("nope")

        registry = ToolRegistry()
        _register(registry, name="bad", operation_type="read", impl=boom)
        with pytest.raises(ZeroDivisionError, match="nope"):
            run_tool(
                registry=registry, session=session, tool_name="bad", tracer=tracer
            )

    def test_failed_log_carries_error_class_and_success_false(
        self, tracer: Any, session: Session,
    ) -> None:
        def boom(s: Session, **kw: Any) -> Any:
            raise ValueError("specific")

        registry = ToolRegistry()
        _register(registry, name="bad", operation_type="read", impl=boom)
        with structlog.testing.capture_logs() as logs:
            with pytest.raises(ValueError):
                run_tool(
                    registry=registry, session=session,
                    tool_name="bad", tracer=tracer,
                )
        failed = next(e for e in logs if e["event"] == "tool.failed")
        assert failed["error_class"] == "ValueError"
        assert failed["success"] is False
        assert failed["tool_name"] == "bad"
        assert isinstance(failed["duration_ms"], float)


# --------------------------------------------------------------------------- #
# Registry interaction
# --------------------------------------------------------------------------- #
class TestRegistryInteraction:
    def test_unknown_tool_name_raises_keyerror(
        self, tracer: Any, session: Session,
    ) -> None:
        with pytest.raises(KeyError, match="nothing-registered"):
            run_tool(
                registry=ToolRegistry(),
                session=session,
                tool_name="nothing-registered",
                tracer=tracer,
            )

    @pytest.mark.parametrize("bad_op", ["create", "update", "delete", "connect"])
    def test_runtime_op_type_recheck_rejects_tampered_tool(
        self, tracer: Any, session: Session, bad_op: str,
    ) -> None:
        """Even if a tool gets into the registry past register(), the runner
        re-checks operation_type and refuses. Defense in depth."""
        registry = ToolRegistry()
        tampered = _FakeTool(
            name="evil", operation_type=bad_op, impl=lambda s, **kw: None,
        )
        # Bypass register() to simulate tampering.
        registry._tools[tampered.name] = tampered  # noqa: SLF001
        with pytest.raises(ForbiddenOperationTypeError) as ei:
            run_tool(
                registry=registry, session=session,
                tool_name="evil", tracer=tracer,
            )
        assert bad_op in str(ei.value)
        assert "registry invariant violated" in str(ei.value)


# --------------------------------------------------------------------------- #
# Spans (AC-S08)
# --------------------------------------------------------------------------- #
class TestSpanEmission:
    def test_span_name_matches_tool_name(
        self,
        tracer: Any,
        session: Session,
        memory_exporter: InMemorySpanExporter,
    ) -> None:
        registry = ToolRegistry()
        _register(
            registry, name="my-tool", operation_type="read",
            impl=lambda s, **kw: None,
        )
        run_tool(
            registry=registry, session=session, tool_name="my-tool", tracer=tracer
        )
        spans = memory_exporter.get_finished_spans()
        assert any(s.name == "my-tool" for s in spans)

    def test_span_carries_standard_attributes(
        self,
        tracer: Any,
        session: Session,
        memory_exporter: InMemorySpanExporter,
    ) -> None:
        registry = ToolRegistry()
        _register(
            registry, name="t1", operation_type="metadata",
            impl=lambda s, **kw: None,
        )
        run_tool(
            registry=registry, session=session, tool_name="t1", tracer=tracer
        )
        span = next(
            s for s in memory_exporter.get_finished_spans() if s.name == "t1"
        )
        assert span.attributes["tool_name"] == "t1"
        assert span.attributes["operation_type"] == "metadata"
        assert span.attributes["request_id"] == "req-test"
        assert isinstance(span.attributes["duration_ms"], float)

    def test_span_status_set_to_error_on_failure(
        self,
        tracer: Any,
        session: Session,
        memory_exporter: InMemorySpanExporter,
    ) -> None:
        def boom(s: Session, **kw: Any) -> Any:
            raise RuntimeError("boom")

        registry = ToolRegistry()
        _register(registry, name="bust", operation_type="read", impl=boom)
        with pytest.raises(RuntimeError):
            run_tool(
                registry=registry, session=session,
                tool_name="bust", tracer=tracer,
            )
        span = next(
            s for s in memory_exporter.get_finished_spans() if s.name == "bust"
        )
        assert span.status.status_code == StatusCode.ERROR
        assert span.attributes["error_class"] == "RuntimeError"
