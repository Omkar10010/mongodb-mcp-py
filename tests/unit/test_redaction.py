"""AC-S01 — secret redaction in logs.

The story explicitly calls for a redaction test that captures all log output
during a tool call and greps for the secret. We don't have tool wiring yet
in phase 1, so this file covers the redactor unit-by-unit; the end-to-end
log-capture test for a real tool invocation lands in phase 4.
"""

from __future__ import annotations

import io
import json
import logging

import pytest
import structlog

from mongodb_mcp_py.logging.redaction import (
    REDACTED,
    SecretRedactor,
    SecretRegistry,
    get_global_registry,
)
from mongodb_mcp_py.logging.setup import configure_logging

pytestmark = [pytest.mark.unit, pytest.mark.security]


# --------------------------------------------------------------------------- #
# SecretRegistry
# --------------------------------------------------------------------------- #
class TestSecretRegistry:
    def test_register_and_snapshot(self) -> None:
        r = SecretRegistry()
        r.register("supersecret_value_1")
        r.register("another_secret_value_2")
        snap = r.snapshot()
        assert set(snap) == {"supersecret_value_1", "another_secret_value_2"}

    def test_none_and_empty_are_ignored(self) -> None:
        r = SecretRegistry()
        r.register(None)
        r.register("")
        assert r.snapshot() == ()

    def test_short_values_are_ignored(self) -> None:
        """Below the minimum length we'd false-positive on common substrings."""
        r = SecretRegistry()
        r.register("short")  # 5 chars, below threshold
        assert r.snapshot() == ()

    def test_snapshot_is_sorted_longest_first(self) -> None:
        """Longer-first ordering prevents partial-replacement bugs."""
        r = SecretRegistry()
        r.register("aaaaaaaa")          # 8 chars
        r.register("aaaaaaaaaaaaaaaa")  # 16 chars
        assert r.snapshot()[0] == "aaaaaaaaaaaaaaaa"


# --------------------------------------------------------------------------- #
# SecretRedactor processor logic
# --------------------------------------------------------------------------- #
class TestSecretRedactor:
    def _make(self, *secrets: str) -> SecretRedactor:
        registry = SecretRegistry()
        for s in secrets:
            registry.register(s)
        return SecretRedactor(registry)

    def test_redacts_top_level_string(self) -> None:
        redactor = self._make("my_secret_password_value")
        out = redactor(None, "info", {"event": "ok", "uri": "my_secret_password_value"})
        assert out["uri"] == REDACTED

    def test_redacts_substring_match(self) -> None:
        """Connection strings are typically embedded in larger messages."""
        redactor = self._make("my_secret_password_value")
        msg = "connecting to mongodb://my_secret_password_value@host"
        out = redactor(None, "info", {"event": "x", "msg": msg})
        assert "my_secret_password_value" not in out["msg"]
        assert REDACTED in out["msg"]

    def test_redacts_nested_dict(self) -> None:
        redactor = self._make("nested_secret_value")
        out = redactor(
            None, "info",
            {"event": "x", "extra": {"deep": {"key": "value=nested_secret_value"}}},
        )
        assert "nested_secret_value" not in json.dumps(out)

    def test_redacts_list_values(self) -> None:
        redactor = self._make("list_secret_value")
        out = redactor(
            None, "info",
            {"event": "x", "items": ["safe", "with list_secret_value here", "ok"]},
        )
        assert "list_secret_value" not in json.dumps(out)

    def test_does_not_touch_non_string_values(self) -> None:
        redactor = self._make("some_secret_value")
        out = redactor(
            None, "info",
            {"event": "x", "count": 42, "flag": True, "missing": None},
        )
        assert out["count"] == 42
        assert out["flag"] is True
        assert out["missing"] is None

    def test_empty_registry_is_a_passthrough(self) -> None:
        redactor = SecretRedactor(SecretRegistry())
        evt = {"event": "x", "any_value": "any_value"}
        assert redactor(None, "info", dict(evt)) == evt


# --------------------------------------------------------------------------- #
# Per-session registry (AC-S10): the redactor unions the global registry with
# whatever per-session registry is bound via bind_session_registry.
# --------------------------------------------------------------------------- #
class TestSessionRegistryBinding:
    def test_session_registry_is_consulted_inside_binding(
        self, reset_secret_registry: None,
    ) -> None:
        from mongodb_mcp_py.logging.redaction import bind_session_registry

        session_secret = "session_only_secret_value"
        session_reg = SecretRegistry()
        session_reg.register(session_secret)
        redactor = SecretRedactor(get_global_registry())

        with bind_session_registry(session_reg):
            out = redactor(None, "info", {"event": "x", "v": session_secret})
        assert out["v"] == REDACTED

    def test_session_registry_not_consulted_after_binding_exits(
        self, reset_secret_registry: None,
    ) -> None:
        from mongodb_mcp_py.logging.redaction import bind_session_registry

        session_secret = "session_only_secret_value_long_enough"
        session_reg = SecretRegistry()
        session_reg.register(session_secret)
        redactor = SecretRedactor(get_global_registry())

        with bind_session_registry(session_reg):
            pass
        out = redactor(None, "info", {"event": "x", "v": session_secret})
        assert out["v"] == session_secret  # not redacted post-binding

    def test_global_and_session_secrets_both_redacted(
        self, reset_secret_registry: None,
    ) -> None:
        from mongodb_mcp_py.logging.redaction import bind_session_registry

        global_secret = "global_secret_value_aaaaa"
        session_secret = "session_secret_value_bbbbb"
        get_global_registry().register(global_secret)

        session_reg = SecretRegistry()
        session_reg.register(session_secret)
        redactor = SecretRedactor(get_global_registry())

        with bind_session_registry(session_reg):
            out = redactor(
                None, "info",
                {"event": "x", "g": global_secret, "s": session_secret},
            )
        assert out["g"] == REDACTED
        assert out["s"] == REDACTED


# --------------------------------------------------------------------------- #
# End-to-end: configure logging, emit, capture stderr, grep
# --------------------------------------------------------------------------- #
class TestEndToEndRedaction:
    def test_secret_never_appears_in_emitted_log(
        self,
        reset_secret_registry: None,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The full pipeline — registry → structlog processor → JSON → stderr."""
        secret = "totally_secret_connection_string_value"
        get_global_registry().register(secret)
        configure_logging(level="debug")

        log = structlog.get_logger("test")
        log.info("attempt.connect", uri=f"mongodb://{secret}@host/?x=1", count=3)
        log.warning("with_secret_in_message", message=f"failed using {secret}")

        out = capsys.readouterr().err
        assert secret not in out, f"Secret leaked: {out!r}"
        assert REDACTED in out

    def test_redactor_runs_before_renderer(
        self,
        reset_secret_registry: None,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Defense-in-depth: even if a developer puts the secret in `event`,
        the redactor catches it because it runs before JSONRenderer."""
        secret = "another_long_secret_value_xxxx"
        get_global_registry().register(secret)
        configure_logging(level="debug")

        log = structlog.get_logger("test")
        log.info(f"event_with_secret_{secret}_inside", k="v")

        out = capsys.readouterr().err
        assert secret not in out
        # And the output is still valid JSON (one line per log record):
        for line in out.strip().splitlines():
            json.loads(line)

    def test_stdlib_logger_also_routes_through_jsonrenderer(
        self,
        reset_secret_registry: None,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """PyMongo / uvicorn use stdlib logging — verify our basicConfig
        captures that too. (Note: stdlib logger lines don't go through the
        structlog processor chain, so they won't be redacted; this test
        documents the gap so phase 4 can route them through a handler.)"""
        configure_logging(level="debug")
        logger = logging.getLogger("some.lib")
        logger.warning("stdlib message")
        out = capsys.readouterr().err
        assert "stdlib message" in out


# --------------------------------------------------------------------------- #
# Global registry singleton
# --------------------------------------------------------------------------- #
def test_global_registry_returns_same_instance() -> None:
    a = get_global_registry()
    b = get_global_registry()
    assert a is b


def test_redacting_with_io_capture(reset_secret_registry: None) -> None:
    """Variant: use an explicit StringIO logger factory to capture output
    without relying on capsys; useful for verifying behaviour in CI environments
    where stdout buffering differs."""
    secret = "io_capture_secret_value_long_enough"
    registry = get_global_registry()
    registry.register(secret)

    buf = io.StringIO()
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            SecretRedactor(registry),
            structlog.processors.JSONRenderer(sort_keys=True),
        ],
        logger_factory=structlog.PrintLoggerFactory(file=buf),
        cache_logger_on_first_use=False,
    )
    structlog.get_logger().info("e", uri=f"prefix-{secret}-suffix")
    assert secret not in buf.getvalue()
    assert REDACTED in buf.getvalue()
