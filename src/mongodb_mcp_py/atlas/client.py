"""Atlas API client (Phase 6).

Authentication uses MongoDB's Service Account flow — OAuth 2.0
client-credentials grant against ``/api/oauth/token``. The resulting Bearer
token is cached with its ``expires_in`` TTL and refreshed automatically as
expiry approaches (a 30-second safety buffer so an in-flight call doesn't
race the token's death).

Atlas v2 endpoints are date-versioned via the ``Accept`` header. We pin to
a specific date so the contract stays stable when MongoDB ships a new
version; bumping :data:`_DEFAULT_API_VERSION` is a deliberate code change.

The client is sync (matches the rest of the codebase per Decision D2) and
thread-safe. Construct one per process at startup and share it across
sessions — the token cache is what makes that worthwhile.

Pending Slice 2 integration: the ``client_secret`` should be registered with
the active session's :class:`SecretRegistry` so the redactor catches it in
log output. That's a wiring concern handled when the Atlas tools land.
"""

from __future__ import annotations

import threading
import time
from types import TracebackType
from typing import Any, Final, Self

import httpx

_DEFAULT_BASE_URL: Final[str] = "https://cloud.mongodb.com"
_DEFAULT_API_VERSION: Final[str] = "2025-03-12"
_DEFAULT_TIMEOUT_S: Final[float] = 30.0
# Refresh the access token this many seconds before its expiry so an
# in-flight request doesn't race the death.
_TOKEN_REFRESH_BUFFER_S: Final[float] = 30.0


class AtlasClientError(Exception):
    """Base class for any Atlas API client failure."""


class AtlasAuthError(AtlasClientError):
    """401/403 from Atlas, or a failed OAuth token fetch."""


class AtlasNotFoundError(AtlasClientError):
    """404 from Atlas — resource doesn't exist or caller lacks read access."""


class AtlasServerError(AtlasClientError):
    """5xx from Atlas. Generally retryable, but the caller decides."""


class _TokenCache:
    """Thread-safe cache for the OAuth access token + its expiry."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._token: str | None = None
        self._expires_at: float = 0.0

    def get(self) -> str | None:
        """Return the cached token if it's still valid, else None."""
        with self._lock:
            if (
                self._token is not None
                and time.monotonic() < self._expires_at - _TOKEN_REFRESH_BUFFER_S
            ):
                return self._token
            return None

    def set(self, token: str, expires_in: float) -> None:
        with self._lock:
            self._token = token
            self._expires_at = time.monotonic() + expires_in

    def clear(self) -> None:
        with self._lock:
            self._token = None
            self._expires_at = 0.0


class AtlasClient:
    """HTTP client for the MongoDB Atlas API v2."""

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        base_url: str = _DEFAULT_BASE_URL,
        api_version: str = _DEFAULT_API_VERSION,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._base_url = base_url.rstrip("/")
        self._api_version = api_version
        # If the caller hands us a client we don't own its lifecycle — same
        # pattern Session uses for an injected MongoClient.
        self._owns_http = http_client is None
        self._http = http_client or httpx.Client(timeout=_DEFAULT_TIMEOUT_S)
        self._tokens = _TokenCache()

    # ------------------------------------------------------------------ #
    # Public surface
    # ------------------------------------------------------------------ #
    def get(
        self, path: str, *, params: dict[str, Any] | None = None,
    ) -> Any:
        """GET against the Atlas API and return parsed JSON.

        ``path`` is relative to ``/api/atlas/v2`` and must start with ``/``.
        Returns whatever the endpoint returns — usually a dict, but some
        endpoints return a list or a primitive.
        """
        return self._request("GET", path, params=params)

    def close(self) -> None:
        """Close the underlying HTTP client if we own it."""
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self._base_url}/api/atlas/v2{path}"
        accept = f"application/vnd.atlas.{self._api_version}+json"

        token = self._access_token()
        response = self._http.request(
            method,
            url,
            params=params,
            headers={"Authorization": f"Bearer {token}", "Accept": accept},
        )
        # 401 means the cached token went bad (e.g. revoked or some clock
        # drift the buffer didn't catch). Wipe cache, fetch fresh, retry
        # once — but only once, so a server stuck on 401 doesn't loop.
        if response.status_code == 401:
            self._tokens.clear()
            token = self._access_token()
            response = self._http.request(
                method,
                url,
                params=params,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": accept,
                },
            )

        self._raise_for_status(response)
        return response.json()

    def _access_token(self) -> str:
        cached = self._tokens.get()
        if cached is not None:
            return cached
        return self._fetch_new_token()

    def _fetch_new_token(self) -> str:
        response = self._http.post(
            f"{self._base_url}/api/oauth/token",
            data={"grant_type": "client_credentials"},
            auth=(self._client_id, self._client_secret),
            headers={"Accept": "application/json"},
        )
        if response.status_code != 200:
            snippet = response.text[:200]
            raise AtlasAuthError(
                f"Atlas OAuth token request failed: "
                f"{response.status_code} {snippet}"
            )
        body = response.json()
        token = body["access_token"]
        expires_in = float(body.get("expires_in", 3600))
        self._tokens.set(token, expires_in)
        return token

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        if response.status_code < 400:
            return
        snippet = response.text[:200]
        if response.status_code in (401, 403):
            raise AtlasAuthError(
                f"{response.status_code} from Atlas: {snippet}"
            )
        if response.status_code == 404:
            raise AtlasNotFoundError(f"404 from Atlas: {snippet}")
        if response.status_code >= 500:
            raise AtlasServerError(
                f"{response.status_code} from Atlas: {snippet}"
            )
        raise AtlasClientError(
            f"{response.status_code} from Atlas: {snippet}"
        )
