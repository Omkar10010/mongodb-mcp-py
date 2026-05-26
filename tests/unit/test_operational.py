"""Operational endpoint tests — /healthz /readyz /metrics (AC-O3, AC-O4)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from httpx import ASGITransport

from mongodb_mcp_py.config.settings import Settings
from mongodb_mcp_py.logging.metrics import (
    AUTH_FAILURES,
    record_auth_failure,
    record_tool_duration,
)
from mongodb_mcp_py.tools._default_registry import build_default_registry
from mongodb_mcp_py.transport import build_fastmcp_server

pytestmark = [pytest.mark.unit, pytest.mark.security]


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
async def _get(app: Any, path: str) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    ) as client:
        return await client.get(path)


def _server_app(settings: Settings) -> Any:
    server = build_fastmcp_server(settings, build_default_registry())
    return server.http_app()


# --------------------------------------------------------------------------- #
# /healthz
# --------------------------------------------------------------------------- #
async def test_healthz_returns_200_status_ok(settings: Settings) -> None:
    response = await _get(_server_app(settings), "/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_healthz_does_not_touch_mongo(
    settings: Settings, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Liveness probe must not cascade into a restart loop when Mongo is the
    actual problem. /healthz never opens a Mongo connection."""
    sentinel = MagicMock(name="MongoClientFactory")
    sentinel.side_effect = RuntimeError("if this fires the test fails")
    monkeypatch.setattr(
        "mongodb_mcp_py.session.session.MongoClient", sentinel,
    )
    response = await _get(_server_app(settings), "/healthz")
    assert response.status_code == 200
    sentinel.assert_not_called()


# --------------------------------------------------------------------------- #
# /readyz
# --------------------------------------------------------------------------- #
async def test_readyz_200_when_mongo_ping_succeeds(
    settings: Settings, monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = MagicMock(name="MongoClientFactory")
    client = MagicMock(name="MongoClient")
    client.admin.command.return_value = {"ok": 1}
    factory.return_value = client
    monkeypatch.setattr(
        "mongodb_mcp_py.session.session.MongoClient", factory,
    )
    response = await _get(_server_app(settings), "/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
    client.admin.command.assert_called_once_with("ping")


async def test_readyz_503_when_mongo_ping_fails(
    settings: Settings, monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = MagicMock(name="MongoClientFactory")
    client = MagicMock(name="MongoClient")

    class _MongoPingFailure(RuntimeError):
        pass

    client.admin.command.side_effect = _MongoPingFailure("connection refused")
    factory.return_value = client
    monkeypatch.setattr(
        "mongodb_mcp_py.session.session.MongoClient", factory,
    )
    response = await _get(_server_app(settings), "/readyz")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["error_class"] == "_MongoPingFailure"


# --------------------------------------------------------------------------- #
# /metrics
# --------------------------------------------------------------------------- #
async def test_metrics_returns_prometheus_text_format(
    settings: Settings,
) -> None:
    # Push observations into both instruments first so they appear in output.
    record_tool_duration("tt-met-1", "read", 0.05, success=True)
    record_auth_failure()
    response = await _get(_server_app(settings), "/metrics")
    assert response.status_code == 200
    body = response.text
    # Prometheus text format markers.
    assert "# HELP mcp_tool_duration_seconds" in body
    assert "# HELP mcp_auth_failures_total" in body
    # Our just-recorded observation.
    assert "tt-met-1" in body


async def test_metrics_endpoint_does_not_require_oauth_when_unset(
    settings: Settings,
) -> None:
    """/metrics is on the same Starlette app as /mcp but it's a custom route
    that's outside the auth-guarded MCP path — it must respond even without
    a Bearer header."""
    response = await _get(_server_app(settings), "/metrics")
    assert response.status_code == 200


# --------------------------------------------------------------------------- #
# _CountingJWTVerifier
# --------------------------------------------------------------------------- #
async def test_counting_jwt_verifier_increments_on_rejected_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A None return from the parent verify_token must bump AUTH_FAILURES."""
    from fastmcp.server.auth.providers.jwt import JWTVerifier

    from mongodb_mcp_py.transport.fastmcp_server import _CountingJWTVerifier

    verifier = _CountingJWTVerifier(
        jwks_uri="https://example.com/.well-known/jwks.json",
        issuer="https://example.com",
        audience="aud",
        algorithm="RS256",
    )
    monkeypatch.setattr(
        JWTVerifier, "verify_token", AsyncMock(return_value=None),
    )
    before = AUTH_FAILURES._value.get()
    result = await verifier.verify_token("bogus-token")
    assert result is None
    assert AUTH_FAILURES._value.get() == before + 1


async def test_counting_jwt_verifier_does_not_increment_on_valid_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When parent returns an AccessToken, the counter must not move."""
    from fastmcp.server.auth import AccessToken
    from fastmcp.server.auth.providers.jwt import JWTVerifier

    from mongodb_mcp_py.transport.fastmcp_server import _CountingJWTVerifier

    verifier = _CountingJWTVerifier(
        jwks_uri="https://example.com/.well-known/jwks.json",
        issuer="https://example.com",
        audience="aud",
        algorithm="RS256",
    )
    fake_token = MagicMock(spec=AccessToken)
    monkeypatch.setattr(
        JWTVerifier, "verify_token", AsyncMock(return_value=fake_token),
    )
    before = AUTH_FAILURES._value.get()
    result = await verifier.verify_token("good-token")
    assert result is fake_token
    assert AUTH_FAILURES._value.get() == before
