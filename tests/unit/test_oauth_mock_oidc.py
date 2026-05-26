"""Mock-OIDC end-to-end auth test (AC-S07, Phase 7 slice 2).

Stands up a minimal "issuer" by:

  * generating an RSA-2048 keypair in a session-scoped fixture;
  * exposing the public key in JWK form via a respx-mocked
    ``/.well-known/jwks.json`` endpoint that FastMCP's JWTVerifier fetches;
  * minting signed JWTs in tests with ``pyjwt`` and the matching private
    key.

The MCP HTTP transport is exercised in-process via ``httpx.AsyncClient``
over ``ASGITransport(server.http_app())`` — no port binding, no separate
uvicorn process. Assertions stay focused on the AUTH BOUNDARY: we verify
that the FastMCP auth middleware rejects unauthenticated / malformed
tokens with 401 and accepts tokens signed with the right key + audience.

Downstream tool execution (which would hit a real MongoDB) is out of
scope here; we don't assert on tool-level success/failure, only on auth.
"""

from __future__ import annotations

import base64
import time
from collections.abc import Iterator
from typing import Any

import httpx
import jwt as pyjwt
import pytest
import respx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, Response

from mongodb_mcp_py.config.settings import Settings
from mongodb_mcp_py.tools._default_registry import build_default_registry
from mongodb_mcp_py.transport import build_fastmcp_server

pytestmark = [pytest.mark.unit, pytest.mark.security]

ISSUER = "https://login.example.com"
AUDIENCE = "mongodb-mcp"
JWKS_URI = f"{ISSUER}/.well-known/jwks.json"
KID = "test-key-1"


# --------------------------------------------------------------------------- #
# Key material + JWK + token minter
# --------------------------------------------------------------------------- #
def _b64u_uint(n: int) -> str:
    """Big-endian base64url-encoded unsigned int (per JWK spec)."""
    byte_length = (n.bit_length() + 7) // 8 or 1
    return (
        base64.urlsafe_b64encode(n.to_bytes(byte_length, "big"))
        .decode("ascii")
        .rstrip("=")
    )


@pytest.fixture(scope="module")
def rsa_private_pem() -> bytes:
    """RSA-2048 private key as PEM bytes, scoped to the module to keep tests
    fast — key generation is the slow part."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )


@pytest.fixture(scope="module")
def jwk(rsa_private_pem: bytes) -> dict[str, str]:
    """Public-half JWK (for the mock /.well-known/jwks.json endpoint)."""
    private = serialization.load_pem_private_key(rsa_private_pem, password=None)
    public_nums = private.public_key().public_numbers()  # type: ignore[union-attr]
    return {
        "kty": "RSA",
        "kid": KID,
        "use": "sig",
        "alg": "RS256",
        "n": _b64u_uint(public_nums.n),
        "e": _b64u_uint(public_nums.e),
    }


def _mint_token(
    private_pem: bytes,
    *,
    scopes: list[str],
    sub: str = "test-user@example.com",
    issuer: str = ISSUER,
    audience: str = AUDIENCE,
    expired: bool = False,
) -> str:
    now = int(time.time())
    payload = {
        "iss": issuer,
        "aud": audience,
        "sub": sub,
        "scope": " ".join(scopes),  # OAuth standard: space-separated.
        "iat": now,
        "exp": now - 60 if expired else now + 3600,
    }
    return pyjwt.encode(
        payload, private_pem, algorithm="RS256", headers={"kid": KID},
    )


# --------------------------------------------------------------------------- #
# Settings / server fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture
def oauth_settings(
    clean_env: None,
    valid_x509_uri: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Settings:
    monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
    monkeypatch.setenv("MDB_MCP_TRANSPORT", "http")
    monkeypatch.setenv("MDB_MCP_HTTP_HOST", "0.0.0.0")  # noqa: S104
    monkeypatch.setenv("MDB_MCP_OAUTH_ISSUER", ISSUER)
    monkeypatch.setenv("MDB_MCP_OAUTH_AUDIENCE", AUDIENCE)
    return Settings()


@pytest.fixture
def mcp_app(oauth_settings: Settings) -> Iterator[Any]:
    """Build the FastMCP server with OAuth wired in and yield its ASGI app."""
    server = build_fastmcp_server(oauth_settings, build_default_registry())
    yield server.http_app()


def _stub_jwks(jwk_doc: dict[str, str]) -> None:
    """Register the JWKS endpoint with respx so JWTVerifier can fetch keys."""
    respx.get(JWKS_URI).mock(
        return_value=Response(200, json={"keys": [jwk_doc]})
    )


async def _post_mcp(
    app: Any, headers: dict[str, str] | None = None,
) -> httpx.Response:
    """Send a minimal MCP request to /mcp via ASGITransport.

    Path is ``/mcp`` (no trailing slash) — FastMCP's default
    ``streamable_http_path``. Sending to ``/mcp/`` triggers a Starlette
    307 redirect that BYPASSES the auth middleware, so tests would see
    307 instead of the real auth-layer status.

    ``raise_app_exceptions=False`` so that exceptions thrown deeper in
    the MCP layer (e.g. ``RuntimeError`` from an un-initialized lifespan
    when a valid token gets past auth) surface as 500 responses instead
    of crashing the test client — keeps the auth-boundary contract under
    test without having to fully bring up the MCP session lifespan.
    """
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    ) as client:
        return await client.post(
            "/mcp",
            headers=headers or {},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/list",
                "params": {},
            },
        )


# --------------------------------------------------------------------------- #
# Auth boundary assertions
# --------------------------------------------------------------------------- #
@respx.mock
async def test_missing_authorization_header_returns_401(
    mcp_app: Any, jwk: dict[str, str],
) -> None:
    """Hitting /mcp/ without any Authorization header is rejected before the
    MCP protocol layer sees the request."""
    _stub_jwks(jwk)
    response = await _post_mcp(mcp_app)
    assert response.status_code == 401


@respx.mock
async def test_invalid_signature_returns_401(
    mcp_app: Any, jwk: dict[str, str], rsa_private_pem: bytes,
) -> None:
    """Token signed by a different key shouldn't validate against our JWKS."""
    _stub_jwks(jwk)
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other_pem = other_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )
    bad_token = _mint_token(other_pem, scopes=["mcp:read"])
    response = await _post_mcp(
        mcp_app, headers={"Authorization": f"Bearer {bad_token}"},
    )
    assert response.status_code == 401


@respx.mock
async def test_wrong_audience_returns_401(
    mcp_app: Any, jwk: dict[str, str], rsa_private_pem: bytes,
) -> None:
    _stub_jwks(jwk)
    token = _mint_token(
        rsa_private_pem, scopes=["mcp:read"], audience="not-mongodb-mcp",
    )
    response = await _post_mcp(
        mcp_app, headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401


@respx.mock
async def test_expired_token_returns_401(
    mcp_app: Any, jwk: dict[str, str], rsa_private_pem: bytes,
) -> None:
    _stub_jwks(jwk)
    token = _mint_token(rsa_private_pem, scopes=["mcp:read"], expired=True)
    response = await _post_mcp(
        mcp_app, headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401


@respx.mock
async def test_valid_token_passes_auth(
    mcp_app: Any, jwk: dict[str, str], rsa_private_pem: bytes,
) -> None:
    """A correctly-signed token addressed to us with the right audience must
    NOT be rejected at the auth layer.

    We don't pin a specific success status because what comes back depends
    on MCP-protocol-layer behavior (the `tools/list` request needs the MCP
    initialize handshake first). The contract that AC-S07 cares about is
    "auth doesn't reject" — i.e. status code is NOT 401.
    """
    _stub_jwks(jwk)
    token = _mint_token(rsa_private_pem, scopes=["mcp:read", "mcp:metadata"])
    response = await _post_mcp(
        mcp_app, headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code != 401, (
        f"Auth layer wrongly rejected a valid token: "
        f"{response.status_code} {response.text!r}"
    )
