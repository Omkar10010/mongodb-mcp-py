"""Atlas API client unit tests (Phase 6 slice 1).

Uses respx to intercept httpx requests so we can assert on the wire-level
behavior — what URLs we hit, what auth header we send, whether the token
gets cached, etc. — without ever touching the real Atlas API.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import httpx
import pytest
import respx
from httpx import Response

from mongodb_mcp_py.atlas import (
    AtlasAuthError,
    AtlasClient,
    AtlasClientError,
    AtlasNotFoundError,
    AtlasServerError,
)

pytestmark = [pytest.mark.unit, pytest.mark.security]


TOKEN_URL = "https://cloud.mongodb.com/api/oauth/token"
API_PREFIX = "https://cloud.mongodb.com/api/atlas/v2"


@pytest.fixture
def client() -> Iterator[AtlasClient]:
    c = AtlasClient(
        client_id="client-id-xyz",
        client_secret="client-secret-abc",
    )
    yield c
    c.close()


# --------------------------------------------------------------------------- #
# OAuth token exchange
# --------------------------------------------------------------------------- #
class TestOAuthFlow:
    @respx.mock
    def test_token_fetched_on_first_request(
        self, client: AtlasClient,
    ) -> None:
        respx.post(TOKEN_URL).mock(
            return_value=Response(
                200,
                json={
                    "access_token": "tk_abc",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
            )
        )
        respx.get(f"{API_PREFIX}/orgs").mock(
            return_value=Response(200, json={"results": []})
        )

        result = client.get("/orgs")
        assert result == {"results": []}

        # First request should have been the OAuth token exchange.
        token_call = respx.calls[0]
        assert str(token_call.request.url) == TOKEN_URL
        auth_header = token_call.request.headers["Authorization"]
        assert auth_header.startswith("Basic ")

    @respx.mock
    def test_atlas_request_carries_bearer_and_version_header(
        self, client: AtlasClient,
    ) -> None:
        respx.post(TOKEN_URL).mock(
            return_value=Response(
                200, json={"access_token": "tk_abc", "expires_in": 3600},
            )
        )
        respx.get(f"{API_PREFIX}/orgs").mock(
            return_value=Response(200, json={"results": []})
        )

        client.get("/orgs")

        api_call = [c for c in respx.calls if "/orgs" in str(c.request.url)][0]
        assert api_call.request.headers["Authorization"] == "Bearer tk_abc"
        assert "application/vnd.atlas." in api_call.request.headers["Accept"]

    @respx.mock
    def test_token_cached_across_requests(
        self, client: AtlasClient,
    ) -> None:
        """Two consecutive calls trigger one OAuth fetch, not two."""
        respx.post(TOKEN_URL).mock(
            return_value=Response(
                200, json={"access_token": "tk_1", "expires_in": 3600},
            )
        )
        respx.get(re.compile(rf"{re.escape(API_PREFIX)}/.*")).mock(
            return_value=Response(200, json={"results": []})
        )

        client.get("/orgs")
        client.get("/groups")

        token_calls = [
            c for c in respx.calls if "oauth/token" in str(c.request.url)
        ]
        assert len(token_calls) == 1


# --------------------------------------------------------------------------- #
# 401 retry path
# --------------------------------------------------------------------------- #
class TestTokenRefresh:
    @respx.mock
    def test_401_triggers_one_refresh_and_retry(
        self, client: AtlasClient,
    ) -> None:
        respx.post(TOKEN_URL).mock(
            side_effect=[
                Response(200, json={"access_token": "tk_old", "expires_in": 3600}),
                Response(200, json={"access_token": "tk_new", "expires_in": 3600}),
            ]
        )
        respx.get(f"{API_PREFIX}/orgs").mock(
            side_effect=[
                Response(401),
                Response(200, json={"results": ["org-1"]}),
            ]
        )

        result = client.get("/orgs")
        assert result == {"results": ["org-1"]}

        api_calls = [
            c for c in respx.calls if "/orgs" in str(c.request.url)
        ]
        assert len(api_calls) == 2
        assert api_calls[0].request.headers["Authorization"] == "Bearer tk_old"
        assert api_calls[1].request.headers["Authorization"] == "Bearer tk_new"

    @respx.mock
    def test_persistent_401_raises_after_one_retry(
        self, client: AtlasClient,
    ) -> None:
        """If 401 keeps coming back even with a fresh token, give up."""
        respx.post(TOKEN_URL).mock(
            return_value=Response(
                200, json={"access_token": "tk", "expires_in": 3600},
            )
        )
        respx.get(f"{API_PREFIX}/orgs").mock(
            return_value=Response(401, text="still unauthorized")
        )

        with pytest.raises(AtlasAuthError):
            client.get("/orgs")

        # Exactly two attempts at the API; no infinite loop.
        api_calls = [
            c for c in respx.calls if "/orgs" in str(c.request.url)
        ]
        assert len(api_calls) == 2


# --------------------------------------------------------------------------- #
# Error mapping
# --------------------------------------------------------------------------- #
class TestErrorMapping:
    @staticmethod
    def _setup_token() -> None:
        respx.post(TOKEN_URL).mock(
            return_value=Response(
                200, json={"access_token": "tk", "expires_in": 3600},
            )
        )

    @respx.mock
    def test_403_raises_atlas_auth_error(
        self, client: AtlasClient,
    ) -> None:
        self._setup_token()
        respx.get(f"{API_PREFIX}/orgs").mock(
            return_value=Response(403, text="forbidden")
        )
        with pytest.raises(AtlasAuthError):
            client.get("/orgs")

    @respx.mock
    def test_404_raises_atlas_not_found_error(
        self, client: AtlasClient,
    ) -> None:
        self._setup_token()
        respx.get(f"{API_PREFIX}/orgs/missing").mock(
            return_value=Response(404, text="not found")
        )
        with pytest.raises(AtlasNotFoundError):
            client.get("/orgs/missing")

    @respx.mock
    def test_500_raises_atlas_server_error(
        self, client: AtlasClient,
    ) -> None:
        self._setup_token()
        respx.get(f"{API_PREFIX}/orgs").mock(
            return_value=Response(500, text="boom")
        )
        with pytest.raises(AtlasServerError):
            client.get("/orgs")

    @respx.mock
    def test_other_4xx_raises_base_atlas_client_error(
        self, client: AtlasClient,
    ) -> None:
        self._setup_token()
        respx.get(f"{API_PREFIX}/orgs").mock(
            return_value=Response(429, text="rate limited")
        )
        # Not auth, not not-found, not 5xx — falls through to base class.
        with pytest.raises(AtlasClientError) as ei:
            client.get("/orgs")
        assert not isinstance(
            ei.value, (AtlasAuthError, AtlasNotFoundError, AtlasServerError)
        )

    @respx.mock
    def test_oauth_token_failure_raises_atlas_auth_error(
        self, client: AtlasClient,
    ) -> None:
        """If the OAuth endpoint refuses the credentials, surface as auth error."""
        respx.post(TOKEN_URL).mock(
            return_value=Response(401, text="invalid client credentials")
        )
        with pytest.raises(AtlasAuthError):
            client.get("/orgs")


# --------------------------------------------------------------------------- #
# Query params
# --------------------------------------------------------------------------- #
@respx.mock
def test_query_params_pass_through(client: AtlasClient) -> None:
    respx.post(TOKEN_URL).mock(
        return_value=Response(
            200, json={"access_token": "tk", "expires_in": 3600},
        )
    )
    respx.get(re.compile(rf"{re.escape(API_PREFIX)}/groups/abc/clusters.*")).mock(
        return_value=Response(200, json={"results": []})
    )

    client.get(
        "/groups/abc/clusters",
        params={"pageNum": 2, "itemsPerPage": 50},
    )

    api_call = [c for c in respx.calls if "clusters" in str(c.request.url)][0]
    assert "pageNum=2" in str(api_call.request.url)
    assert "itemsPerPage=50" in str(api_call.request.url)


# --------------------------------------------------------------------------- #
# Lifecycle (close, injected client)
# --------------------------------------------------------------------------- #
def test_context_manager_closes_owned_http_client() -> None:
    c = AtlasClient(client_id="x", client_secret="y")
    with c:
        assert not c._http.is_closed  # noqa: SLF001 — test-only access
    assert c._http.is_closed  # noqa: SLF001


def test_injected_http_client_not_closed_by_atlas_client() -> None:
    """When an httpx.Client is injected, the caller owns its lifecycle."""
    injected = httpx.Client()
    try:
        with AtlasClient(
            client_id="x", client_secret="y", http_client=injected,
        ):
            pass
        assert not injected.is_closed
    finally:
        injected.close()
