"""Shared pytest fixtures."""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest


@pytest.fixture(scope="session")
def dummy_cert_path(tmp_path_factory: pytest.TempPathFactory) -> str:
    """A real, readable file path usable as ``tlsCertificateKeyFile``.

    pymongo's URI parser, when called with ``validate=True``, opens the cert
    file as part of option validation. Tests therefore need an actual file on
    disk. Returned as a POSIX-style path so it embeds cleanly into a Mongo
    connection-string URI on any platform.
    """
    cert_dir = tmp_path_factory.mktemp("x509_certs")
    cert_file = cert_dir / "client.pem"
    cert_file.write_text("dummy cert content\n")
    return cert_file.as_posix()


@pytest.fixture(autouse=True)
def _mock_pymongo_srv_resolver(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop pymongo from doing live DNS for ``mongodb+srv://`` test URIs.

    Why autouse: many tests use ``mongodb+srv://example.mongodb.net/...`` and
    ``parse_uri(validate=True)`` eagerly resolves SRV + TXT records. Without
    this patch every such test fails with ConfigurationError before reaching
    the project's own validator. The fake resolver returns a single canned
    host derived from the fqdn so any downstream sanity check (e.g. parent-
    domain match in pymongo) is satisfied.
    """

    class _FakeSrvResolver:
        def __init__(self, fqdn: str, *_args: Any, **_kwargs: Any) -> None:
            self._fqdn = fqdn

        def get_hosts(self) -> list[tuple[str, int]]:
            return [(f"shard-00-00.{self._fqdn}", 27017)]

        def get_hosts_and_min_ttl(self) -> tuple[list[tuple[str, int]], int]:
            return self.get_hosts(), 60

        def get_options(self) -> None:
            return None

    monkeypatch.setattr(
        "pymongo.synchronous.uri_parser._SrvResolver",
        _FakeSrvResolver,
    )


@pytest.fixture
def valid_x509_uri(dummy_cert_path: str) -> str:
    """The reference valid X.509 connection string, with a real cert path."""
    return (
        "mongodb+srv://example.mongodb.net/"
        "?authSource=%24external"
        "&authMechanism=MONGODB-X509"
        "&tls=true"
        f"&tlsCertificateKeyFile={dummy_cert_path}"
    )


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Strip all MDB_MCP_* env vars so each test starts from a clean slate.

    pydantic-settings reads env on instantiation, which makes tests inherit
    whatever shell the developer ran ``pytest`` from. Wipe it.
    """
    for key in list(os.environ):
        if key.startswith(("MDB_MCP_", "OTEL_")):
            monkeypatch.delenv(key, raising=False)
    yield


@pytest.fixture
def reset_secret_registry() -> Iterator[None]:
    """Reset the process-global secret registry between tests.

    The registry is intentionally append-only in production. For tests we
    reach in and clear it; this is the one place that's allowed to.
    """
    from mongodb_mcp_py.logging.redaction import get_global_registry

    registry = get_global_registry()
    registry._secrets.clear()  # noqa: SLF001 — test-only reset
    yield
    registry._secrets.clear()  # noqa: SLF001


@pytest.fixture
def settings(
    clean_env: None,
    valid_x509_uri: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    """A loaded ``Settings`` whose connection_string is the canonical valid URI.

    Imported lazily so test files that don't need ``Settings`` aren't paying
    pydantic-settings import cost.
    """
    from mongodb_mcp_py.config.settings import Settings

    monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
    monkeypatch.setenv("MDB_MCP_TRANSPORT", "stdio")
    return Settings()
