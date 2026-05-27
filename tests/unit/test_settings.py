"""Settings loader tests.

Covers:
  * AC-C2 — Settings rejects bad connection strings at load time.
  * AC-S07 — HTTP transport on a non-loopback host requires OAUTH_ISSUER.
  * AC-S01 — connection_string is SecretStr; repr/str hide the value.
"""

from __future__ import annotations

import pytest

from mongodb_mcp_py.config.settings import Settings, SettingsError

pytestmark = [pytest.mark.unit, pytest.mark.security]


# --------------------------------------------------------------------------- #
# AC-C2 — load-time validation
# --------------------------------------------------------------------------- #
class TestX509GateAtLoadTime:
    def test_valid_uri_loads(
        self,
        clean_env: None,
        valid_x509_uri: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
        settings = Settings()
        assert settings.connection_string.get_secret_value() == valid_x509_uri

    def test_userpass_uri_is_rejected(
        self,
        clean_env: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv(
            "MDB_MCP_CONNECTION_STRING",
            "mongodb://alice:hunter2@example.com/?authSource=admin",
        )
        with pytest.raises(SettingsError) as ei:
            Settings()
        # The wrapped error should still mention the X.509 problem.
        assert "X509" in str(ei.value) or "x509" in str(ei.value).lower() \
            or "MONGODB-X509" in str(ei.value)

    def test_missing_connection_string_is_rejected(
        self,
        clean_env: None,
    ) -> None:
        # _env_file=None bypasses the repo's .env (which would otherwise
        # satisfy the required field and mask the missing-value path).
        with pytest.raises(SettingsError):
            Settings(_env_file=None)  # type: ignore[call-arg]


# --------------------------------------------------------------------------- #
# AC-S07 — OAuth required when HTTP + non-loopback
# --------------------------------------------------------------------------- #
class TestOauthStartupGate:
    def test_http_on_loopback_does_not_require_oauth(
        self,
        clean_env: None,
        valid_x509_uri: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
        monkeypatch.setenv("MDB_MCP_TRANSPORT", "http")
        monkeypatch.setenv("MDB_MCP_HTTP_HOST", "127.0.0.1")
        settings = Settings()  # no OAuth set — should still load
        assert settings.transport == "http"

    def test_http_on_localhost_does_not_require_oauth(
        self,
        clean_env: None,
        valid_x509_uri: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
        monkeypatch.setenv("MDB_MCP_TRANSPORT", "http")
        monkeypatch.setenv("MDB_MCP_HTTP_HOST", "localhost")
        Settings()  # loads OK

    def test_http_on_public_host_without_oauth_is_rejected(
        self,
        clean_env: None,
        valid_x509_uri: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
        monkeypatch.setenv("MDB_MCP_TRANSPORT", "http")
        monkeypatch.setenv("MDB_MCP_HTTP_HOST", "0.0.0.0")  # noqa: S104
        with pytest.raises(SettingsError) as ei:
            Settings()
        assert "OAUTH" in str(ei.value).upper()

    def test_http_on_public_host_with_oauth_loads(
        self,
        clean_env: None,
        valid_x509_uri: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
        monkeypatch.setenv("MDB_MCP_TRANSPORT", "http")
        monkeypatch.setenv("MDB_MCP_HTTP_HOST", "0.0.0.0")  # noqa: S104
        monkeypatch.setenv("MDB_MCP_OAUTH_ISSUER", "https://login.example.com")
        monkeypatch.setenv("MDB_MCP_OAUTH_AUDIENCE", "mongodb-mcp")
        settings = Settings()
        assert settings.oauth_issuer == "https://login.example.com"

    def test_stdio_transport_never_requires_oauth(
        self,
        clean_env: None,
        valid_x509_uri: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
        monkeypatch.setenv("MDB_MCP_TRANSPORT", "stdio")
        Settings()  # loads OK regardless of host/oauth


# --------------------------------------------------------------------------- #
# AC-S01 — SecretStr behavior
# --------------------------------------------------------------------------- #
class TestSecretStrSafety:
    def test_repr_does_not_leak_connection_string(
        self,
        clean_env: None,
        valid_x509_uri: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
        settings = Settings()
        # repr() must not contain the raw URI
        assert valid_x509_uri not in repr(settings)
        assert valid_x509_uri not in str(settings)

    def test_atlas_client_secret_is_redacted_in_repr(
        self,
        clean_env: None,
        valid_x509_uri: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        secret = "sk_atlas_supersecret_value_12345"
        monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
        monkeypatch.setenv("MDB_MCP_ATLAS_CLIENT_ID", "client123")
        monkeypatch.setenv("MDB_MCP_ATLAS_CLIENT_SECRET", secret)
        settings = Settings()
        assert secret not in repr(settings)


# --------------------------------------------------------------------------- #
# AC-S05 — extra='forbid' on settings
# --------------------------------------------------------------------------- #
def test_unknown_env_var_is_ignored_but_unknown_field_kwarg_is_rejected(
    clean_env: None,
    valid_x509_uri: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """pydantic-settings ignores unknown env vars but rejects unknown kwargs.

    The kwargs path matters when code constructs Settings programmatically
    (tests, future plugin loaders). The env path is intentionally lax — we
    don't want to fail on every OTEL_* var the platform sets.
    """
    monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
    monkeypatch.setenv("MDB_MCP_TOTALLY_BOGUS_KEY", "x")  # ignored
    Settings()  # OK

    # But a typo in code is caught:
    with pytest.raises(SettingsError):
        Settings(typo_field="x")  # type: ignore[call-arg]
