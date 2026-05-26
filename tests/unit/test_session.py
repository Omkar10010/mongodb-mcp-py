"""Per-request Session lifecycle tests (AC-S10, Phase 3).

Covers context-manager semantics (contextvar bind/unbind, MongoClient lazy
construction + close on exit), per-session redaction inside the with-block,
and isolation between two concurrent sessions running on different threads.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any
from unittest.mock import MagicMock

import pytest
import structlog

from mongodb_mcp_py.config.settings import Settings
from mongodb_mcp_py.session import Session

pytestmark = [pytest.mark.unit, pytest.mark.security]


@pytest.fixture
def stub_mongo_client(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Replace MongoClient with a MagicMock factory inside the session module."""
    factory = MagicMock(name="MongoClientFactory")
    factory.return_value = MagicMock(name="MongoClientInstance")
    monkeypatch.setattr("mongodb_mcp_py.session.session.MongoClient", factory)
    return factory


# --------------------------------------------------------------------------- #
# Lifecycle and contextvar binding
# --------------------------------------------------------------------------- #
class TestSessionLifecycle:
    def test_default_request_id_is_a_uuid(self, settings: Settings) -> None:
        with Session.from_settings(settings) as session:
            assert len(session.request_id) == 36
            assert session.request_id.count("-") == 4

    def test_explicit_request_id_is_preserved(self, settings: Settings) -> None:
        with Session.from_settings(settings, request_id="abc-123") as session:
            assert session.request_id == "abc-123"

    def test_contextvars_bound_inside_with_block(self, settings: Settings) -> None:
        with Session.from_settings(
            settings,
            request_id="req-42",
            mcp_session_id="mcp-7",
            auth_sub="user@example.com",
        ):
            ctx = structlog.contextvars.get_contextvars()
            assert ctx.get("request_id") == "req-42"
            assert ctx.get("mcp_session_id") == "mcp-7"
            assert ctx.get("auth_sub") == "user@example.com"

    def test_contextvars_unbound_after_exit(self, settings: Settings) -> None:
        with Session.from_settings(settings, request_id="req-out"):
            pass
        ctx = structlog.contextvars.get_contextvars()
        assert "request_id" not in ctx
        assert "mcp_session_id" not in ctx
        assert "auth_sub" not in ctx

    def test_optional_fields_omitted_from_contextvars(
        self, settings: Settings,
    ) -> None:
        with Session.from_settings(settings, request_id="req-min"):
            ctx = structlog.contextvars.get_contextvars()
            assert "request_id" in ctx
            assert "mcp_session_id" not in ctx
            assert "auth_sub" not in ctx


# --------------------------------------------------------------------------- #
# MongoClient lifecycle (lazy construct, close on exit)
# --------------------------------------------------------------------------- #
class TestMongoClientLifecycle:
    def test_mongo_client_is_lazy(
        self, settings: Settings, stub_mongo_client: MagicMock,
    ) -> None:
        with Session.from_settings(settings):
            stub_mongo_client.assert_not_called()

    def test_mongo_client_constructed_on_first_access(
        self, settings: Settings, stub_mongo_client: MagicMock,
    ) -> None:
        with Session.from_settings(settings) as session:
            client = session.mongo
            stub_mongo_client.assert_called_once_with(
                settings.connection_string.get_secret_value()
            )
            assert client is stub_mongo_client.return_value

    def test_mongo_client_is_cached_within_session(
        self, settings: Settings, stub_mongo_client: MagicMock,
    ) -> None:
        with Session.from_settings(settings) as session:
            assert session.mongo is session.mongo
        stub_mongo_client.assert_called_once()

    def test_mongo_client_closed_on_exit(
        self, settings: Settings, stub_mongo_client: MagicMock,
    ) -> None:
        with Session.from_settings(settings) as session:
            _ = session.mongo
        stub_mongo_client.return_value.close.assert_called_once()

    def test_no_close_when_client_never_accessed(
        self, settings: Settings, stub_mongo_client: MagicMock,
    ) -> None:
        with Session.from_settings(settings):
            pass
        stub_mongo_client.return_value.close.assert_not_called()

    def test_mongo_client_closed_even_when_body_raises(
        self, settings: Settings, stub_mongo_client: MagicMock,
    ) -> None:
        with pytest.raises(RuntimeError, match="boom"):
            with Session.from_settings(settings) as session:
                _ = session.mongo
                raise RuntimeError("boom")
        stub_mongo_client.return_value.close.assert_called_once()


# --------------------------------------------------------------------------- #
# Explicit constructor + injected client (integration-test path)
# --------------------------------------------------------------------------- #
class TestExplicitConstructor:
    def test_connection_string_constructor_works(self) -> None:
        """Session(connection_string=...) is the integration-test path; doesn't
        require Settings (X.509 gate bypassed by design)."""
        uri = "mongodb://testhost:27017/test"
        with Session(connection_string=uri, request_id="t1") as session:
            assert session.request_id == "t1"

    def test_injected_mongo_client_is_returned_as_is(self) -> None:
        injected = MagicMock(name="InjectedClient")
        with Session(
            connection_string="mongodb://testhost:27017",
            mongo_client=injected,
        ) as session:
            assert session.mongo is injected

    def test_injected_mongo_client_not_closed_on_exit(self) -> None:
        """Caller owns the lifecycle of an injected client."""
        injected = MagicMock(name="InjectedClient")
        with Session(
            connection_string="mongodb://testhost:27017",
            mongo_client=injected,
        ):
            pass
        injected.close.assert_not_called()

    def test_from_settings_seeds_connection_string_from_settings(
        self, settings: Settings,
    ) -> None:
        """from_settings is sugar over the explicit constructor."""
        # The reference URI is registered as a session secret on enter; we
        # verify the registry contains its value (proving from_settings
        # forwarded the connection_string correctly).
        with Session.from_settings(settings) as session:
            assert (
                settings.connection_string.get_secret_value()
                in session.secrets.snapshot()
            )


# --------------------------------------------------------------------------- #
# Atlas client lifecycle (Phase 6)
# --------------------------------------------------------------------------- #
class TestAtlasClientLifecycle:
    def test_atlas_raises_when_not_configured(self) -> None:
        with Session(connection_string="mongodb://test:27017") as session:
            with pytest.raises(RuntimeError, match="ATLAS_CLIENT_ID"):
                _ = session.atlas

    def test_atlas_lazy_constructed_from_credentials(self) -> None:
        with Session(
            connection_string="mongodb://test:27017",
            atlas_client_id="cid",
            atlas_client_secret="csecret_long_enough",
        ) as session:
            client = session.atlas
            from mongodb_mcp_py.atlas import AtlasClient
            assert isinstance(client, AtlasClient)
            # Cached: same instance on second access.
            assert session.atlas is client

    def test_atlas_client_secret_registered_in_session_secrets(self) -> None:
        """The secret must be in the session's redaction set even before
        anyone touches session.atlas."""
        secret = "csecret_long_enough_to_register"
        with Session(
            connection_string="mongodb://test:27017",
            atlas_client_id="cid",
            atlas_client_secret=secret,
        ) as session:
            assert secret in session.secrets.snapshot()

    def test_injected_atlas_client_is_returned_as_is(self) -> None:
        injected = MagicMock(name="AtlasClient")
        with Session(
            connection_string="mongodb://test:27017",
            atlas_client=injected,
        ) as session:
            assert session.atlas is injected

    def test_injected_atlas_client_not_closed_on_exit(self) -> None:
        injected = MagicMock(name="AtlasClient")
        with Session(
            connection_string="mongodb://test:27017",
            atlas_client=injected,
        ):
            pass
        injected.close.assert_not_called()

    def test_owned_atlas_client_closed_on_exit(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        constructed = MagicMock(name="AtlasClient")
        factory = MagicMock(return_value=constructed)
        monkeypatch.setattr(
            "mongodb_mcp_py.session.session.AtlasClient", factory,
        )
        with Session(
            connection_string="mongodb://test:27017",
            atlas_client_id="cid",
            atlas_client_secret="csecret_long_enough",
        ) as session:
            _ = session.atlas
        constructed.close.assert_called_once()

    def test_from_settings_forwards_atlas_credentials(
        self,
        clean_env: None,
        valid_x509_uri: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from mongodb_mcp_py.config.settings import Settings

        monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
        monkeypatch.setenv("MDB_MCP_ATLAS_CLIENT_ID", "client-123")
        monkeypatch.setenv("MDB_MCP_ATLAS_CLIENT_SECRET", "shh_supersecret_atlas")
        settings = Settings()
        with Session.from_settings(settings) as session:
            assert "shh_supersecret_atlas" in session.secrets.snapshot()


# --------------------------------------------------------------------------- #
# Per-session redaction
# --------------------------------------------------------------------------- #
class TestSessionRedaction:
    def test_connection_string_redacted_inside_session(
        self,
        settings: Settings,
        reset_secret_registry: None,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A log line emitted inside the session must not leak the URI."""
        from mongodb_mcp_py.logging.setup import configure_logging

        configure_logging(level="info")
        conn = settings.connection_string.get_secret_value()

        with Session.from_settings(settings):
            log = structlog.get_logger("test.in_session")
            log.info("event.with.secret", uri=conn)

        captured = capsys.readouterr()
        assert conn not in captured.out
        assert "***REDACTED***" in captured.out

    def test_secret_is_no_longer_redacted_after_session_exit(
        self,
        settings: Settings,
        reset_secret_registry: None,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The per-session registry is scoped to the with-block; after exit the
        redactor stops seeing the connection string (assuming nobody else
        registered it globally)."""
        from mongodb_mcp_py.logging.setup import configure_logging

        configure_logging(level="info")
        conn = settings.connection_string.get_secret_value()

        with Session.from_settings(settings):
            pass
        capsys.readouterr()  # drop any output from inside the session

        log = structlog.get_logger("test.after_session")
        log.info("event.after", uri=conn)

        captured = capsys.readouterr()
        assert conn in captured.out


# --------------------------------------------------------------------------- #
# AC-S10 concurrency: two sessions on two threads stay isolated
# --------------------------------------------------------------------------- #
class TestConcurrentSessionIsolation:
    def test_two_threads_redact_only_their_own_secret(
        self,
        reset_secret_registry: None,
    ) -> None:
        """Each thread's per-session SecretRegistry is invisible to the other.

        The redactor reads its session registry from a ContextVar, which is
        thread-local in the absence of explicit context propagation. This test
        runs the redactor in two worker threads, each bound to its own
        registry; each should scrub only its own secret from a payload that
        contains both.
        """
        from mongodb_mcp_py.logging.redaction import (
            SecretRedactor,
            SecretRegistry,
            bind_session_registry,
            get_global_registry,
        )

        secret_a = "session_aaaaaaaa_unique_marker_A"
        secret_b = "session_bbbbbbbb_unique_marker_B"
        redactor = SecretRedactor(get_global_registry())
        payload = f"{secret_a} and {secret_b}"

        def run(my_secret: str) -> dict[str, Any]:
            reg = SecretRegistry()
            reg.register(my_secret)
            with bind_session_registry(reg):
                return redactor(None, "info", {"event": "x", "payload": payload})

        with ThreadPoolExecutor(max_workers=2) as ex:
            fut_a = ex.submit(run, secret_a)
            fut_b = ex.submit(run, secret_b)
            out_a = fut_a.result()
            out_b = fut_b.result()

        # Thread A redacted A but left B alone.
        assert secret_a not in out_a["payload"]
        assert secret_b in out_a["payload"]
        # Thread B redacted B but left A alone.
        assert secret_b not in out_b["payload"]
        assert secret_a in out_b["payload"]
