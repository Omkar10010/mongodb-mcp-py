"""Prometheus instruments (AC-O4).

Two metrics surface today:

  * ``mcp_tool_duration_seconds`` — histogram of every tool invocation's
    wall-clock time, labeled by tool name, operation type, and outcome
    (success=True/False). Drives the dashboards and latency-budget
    alarms.
  * ``mcp_auth_failures_total`` — counter incremented every time the
    JWTVerifier rejects a token. Doesn't try to attribute *why* the
    token was rejected (audience mismatch vs expired vs bad sig — the
    structlog event captures that); the metric is for "is the server
    suddenly seeing a wall of 401s?" alarming.

Instruments live at module level so anything that imports the module
gets the same registry. The runner imports ``record_tool_duration`` and
the counting JWTVerifier subclass imports ``record_auth_failure``;
nothing else should write metrics, but if it did it'd just push to the
same underlying instrument.
"""

from __future__ import annotations

from typing import Final

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

# Histogram buckets matched to the AC-S05 maxTimeMS cap (10s) — tools
# that finish near the cap are interesting; sub-millisecond tools collapse
# into the lowest bucket which is fine.
_DURATION_BUCKETS: Final[tuple[float, ...]] = (
    0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0,
)

TOOL_DURATION = Histogram(
    "mcp_tool_duration_seconds",
    "Tool execution wall-clock time, in seconds.",
    labelnames=("tool_name", "operation_type", "success"),
    buckets=_DURATION_BUCKETS,
)

AUTH_FAILURES = Counter(
    "mcp_auth_failures_total",
    "Number of incoming HTTP requests rejected by the JWT verifier.",
)


def record_tool_duration(
    tool_name: str, operation_type: str, duration_seconds: float, *, success: bool,
) -> None:
    """Record a single tool invocation in the latency histogram."""
    TOOL_DURATION.labels(
        tool_name=tool_name,
        operation_type=operation_type,
        success=str(success).lower(),
    ).observe(duration_seconds)


def record_auth_failure() -> None:
    """Increment the auth-failure counter (called from the JWT verifier)."""
    AUTH_FAILURES.inc()


def render_metrics() -> tuple[bytes, str]:
    """Encode the current metric values as Prometheus text format.

    Returns ``(body, content_type)`` ready for a Starlette ``Response``.
    """
    return generate_latest(), CONTENT_TYPE_LATEST
