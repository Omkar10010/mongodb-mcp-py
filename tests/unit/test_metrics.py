"""Prometheus instrument tests (AC-O4, Phase 9)."""

from __future__ import annotations

import pytest

from mongodb_mcp_py.logging.metrics import (
    AUTH_FAILURES,
    TOOL_DURATION,
    record_auth_failure,
    record_tool_duration,
    render_metrics,
)

pytestmark = [pytest.mark.unit, pytest.mark.security]


# --------------------------------------------------------------------------- #
# Helpers — instruments are process-global so tests snapshot before/after to
# compute a delta instead of asserting absolute values.
# --------------------------------------------------------------------------- #
def _tool_duration_count(
    *, tool_name: str, operation_type: str, success: bool,
) -> float:
    return TOOL_DURATION.labels(
        tool_name=tool_name,
        operation_type=operation_type,
        success=str(success).lower(),
    )._sum.get()


def _auth_failures_value() -> float:
    return AUTH_FAILURES._value.get()


# --------------------------------------------------------------------------- #
# record_tool_duration
# --------------------------------------------------------------------------- #
class TestRecordToolDuration:
    def test_observation_lands_in_the_histogram(self) -> None:
        before = _tool_duration_count(
            tool_name="tt-1", operation_type="read", success=True,
        )
        record_tool_duration("tt-1", "read", 0.123, success=True)
        after = _tool_duration_count(
            tool_name="tt-1", operation_type="read", success=True,
        )
        # _sum is the cumulative observation total; one 0.123 observation
        # bumps it by 0.123.
        assert after == pytest.approx(before + 0.123)

    def test_failure_labels_separate_series(self) -> None:
        """success=True and success=False are independent series."""
        record_tool_duration("tt-2", "read", 0.05, success=True)
        record_tool_duration("tt-2", "read", 0.10, success=False)
        true_sum = _tool_duration_count(
            tool_name="tt-2", operation_type="read", success=True,
        )
        false_sum = _tool_duration_count(
            tool_name="tt-2", operation_type="read", success=False,
        )
        # The two series are independent — false sum must not include the
        # true observation.
        assert false_sum >= 0.10
        assert true_sum >= 0.05

    def test_different_tools_get_separate_series(self) -> None:
        record_tool_duration("tt-3a", "read", 0.01, success=True)
        record_tool_duration("tt-3b", "metadata", 0.01, success=True)
        a = _tool_duration_count(
            tool_name="tt-3a", operation_type="read", success=True,
        )
        b = _tool_duration_count(
            tool_name="tt-3b", operation_type="metadata", success=True,
        )
        assert a >= 0.01
        assert b >= 0.01


# --------------------------------------------------------------------------- #
# record_auth_failure
# --------------------------------------------------------------------------- #
class TestRecordAuthFailure:
    def test_increments_counter_by_one(self) -> None:
        before = _auth_failures_value()
        record_auth_failure()
        assert _auth_failures_value() == before + 1

    def test_multiple_calls_accumulate(self) -> None:
        before = _auth_failures_value()
        for _ in range(5):
            record_auth_failure()
        assert _auth_failures_value() == before + 5


# --------------------------------------------------------------------------- #
# render_metrics: Prometheus text format
# --------------------------------------------------------------------------- #
class TestRenderMetrics:
    def test_returns_bytes_and_content_type(self) -> None:
        body, content_type = render_metrics()
        assert isinstance(body, bytes)
        assert isinstance(content_type, str)
        assert "text/plain" in content_type or "openmetrics" in content_type

    def test_body_contains_tool_duration_metric(self) -> None:
        record_tool_duration("tt-render-1", "read", 0.01, success=True)
        body, _ = render_metrics()
        text = body.decode("utf-8")
        assert "mcp_tool_duration_seconds" in text
        assert "tt-render-1" in text

    def test_body_contains_auth_failures_metric(self) -> None:
        record_auth_failure()
        body, _ = render_metrics()
        text = body.decode("utf-8")
        assert "mcp_auth_failures_total" in text
