"""Elicitation helper tests (AC-S06, Phase 8).

The helper is forward-looking — no v1 tool calls it (AC-C1 / AC-S02 keep
this build read-only). Tests cover the structural contract:

  * always returns False (v1 safe default);
  * always emits ``tool.confirmation_required`` telemetry;
  * the log's ``reason`` field distinguishes "client lacks capability"
    from "v1 has no destructive tools";
  * defensive against malformed contexts (no AttributeError leaks out).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
import structlog

from mongodb_mcp_py.security import request_confirmation
from mongodb_mcp_py.security.elicitation import _supports_elicitation

pytestmark = [pytest.mark.unit, pytest.mark.security]


def _ctx_without_elicitation() -> Any:
    caps = SimpleNamespace(elicitation=None)
    session = SimpleNamespace(client_capabilities=caps)
    return SimpleNamespace(session=session)


def _ctx_with_elicitation() -> Any:
    # A truthy elicitation value is enough; real MCP capability is an
    # object, but bool() is all we check.
    caps = SimpleNamespace(elicitation=object())
    session = SimpleNamespace(client_capabilities=caps)
    return SimpleNamespace(session=session)


# --------------------------------------------------------------------------- #
# _supports_elicitation
# --------------------------------------------------------------------------- #
class TestSupportsElicitation:
    def test_true_when_capability_advertised(self) -> None:
        assert _supports_elicitation(_ctx_with_elicitation()) is True

    def test_false_when_capability_is_none(self) -> None:
        assert _supports_elicitation(_ctx_without_elicitation()) is False

    def test_false_when_ctx_has_no_session(self) -> None:
        assert _supports_elicitation(SimpleNamespace()) is False

    def test_false_when_ctx_is_none(self) -> None:
        assert _supports_elicitation(None) is False

    def test_false_when_session_has_no_client_capabilities(self) -> None:
        assert _supports_elicitation(SimpleNamespace(session=SimpleNamespace())) is False

    def test_false_on_arbitrary_attribute_error_chain(self) -> None:
        """Bare MagicMock would return truthy attrs for any chain; verify the
        helper actually checks the bool of the final value."""
        ctx = MagicMock(name="ctx")
        ctx.session.client_capabilities.elicitation = False
        assert _supports_elicitation(ctx) is False


# --------------------------------------------------------------------------- #
# request_confirmation — structural contract
# --------------------------------------------------------------------------- #
class TestRequestConfirmation:
    def test_returns_false_unconditionally_in_v1(self) -> None:
        """Both branches return False in v1 — destructive tools don't ship."""
        assert request_confirmation(
            _ctx_without_elicitation(), "Confirm?",
        ) is False
        assert request_confirmation(
            _ctx_with_elicitation(), "Confirm?",
        ) is False

    def test_emits_telemetry_with_no_capability_reason(self) -> None:
        with structlog.testing.capture_logs() as logs:
            request_confirmation(
                _ctx_without_elicitation(),
                "Drop collection users?",
                tool_name="drop-collection",
            )
        entry = next(
            log for log in logs if log["event"] == "tool.confirmation_required"
        )
        assert entry["reason"] == "no_elicitation_capability"
        assert entry["outcome"] == "refused"
        assert entry["tool_name"] == "drop-collection"
        assert entry["message"] == "Drop collection users?"

    def test_emits_telemetry_with_v1_stub_reason_when_capability_present(
        self,
    ) -> None:
        with structlog.testing.capture_logs() as logs:
            request_confirmation(
                _ctx_with_elicitation(),
                "Continue?",
                tool_name="future-write-tool",
            )
        entry = next(
            log for log in logs if log["event"] == "tool.confirmation_required"
        )
        assert entry["reason"] == "v1_no_destructive_tools"
        assert entry["outcome"] == "refused"

    def test_telemetry_event_id_matches_eventid_enum(self) -> None:
        """The log event name must match ``EventID.TOOL_CONFIRMATION_REQUIRED``
        so dashboards and grep queries stay aligned."""
        from mongodb_mcp_py.logging.events import EventID

        with structlog.testing.capture_logs() as logs:
            request_confirmation(_ctx_without_elicitation(), "x")
        assert logs[-1]["event"] == EventID.TOOL_CONFIRMATION_REQUIRED.value

    def test_tool_name_optional(self) -> None:
        """Calling without tool_name should still emit (with tool_name=None)."""
        with structlog.testing.capture_logs() as logs:
            request_confirmation(_ctx_without_elicitation(), "x")
        entry = logs[-1]
        assert entry["tool_name"] is None

    def test_does_not_raise_on_malformed_context(self) -> None:
        """A None ctx or missing-attribute ctx must not propagate
        AttributeError out of the helper."""
        assert request_confirmation(None, "x") is False
        assert request_confirmation(SimpleNamespace(), "x") is False
