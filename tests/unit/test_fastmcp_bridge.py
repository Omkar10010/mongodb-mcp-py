"""FastMCP transport bridge tests (Phase 7 slice 1)."""

from __future__ import annotations

import inspect
from typing import Any
from unittest.mock import MagicMock

import pytest

from mongodb_mcp_py.config.settings import Settings
from mongodb_mcp_py.tools import Tool, ToolRegistry
from mongodb_mcp_py.tools._default_registry import build_default_registry
from mongodb_mcp_py.tools.list_databases import list_databases
from mongodb_mcp_py.transport import build_fastmcp_server
from mongodb_mcp_py.transport.fastmcp_server import (
    _build_auth_check_for_operation_type,
    _build_callable,
    _build_oauth_provider,
    _params_from_input_model,
    _parse_scopes,
)

pytestmark = [pytest.mark.unit, pytest.mark.security]


# --------------------------------------------------------------------------- #
# Default registry
# --------------------------------------------------------------------------- #
class TestDefaultRegistry:
    def test_contains_all_17_tools(self) -> None:
        registry = build_default_registry()
        assert len(registry) == 17

    def test_contains_mongo_tools(self) -> None:
        registry = build_default_registry()
        for name in (
            "list-databases", "list-collections", "collection-indexes",
            "collection-schema", "db-stats", "count", "explain",
            "find", "aggregate",
        ):
            assert name in registry, f"missing Mongo tool: {name}"

    def test_contains_atlas_tools(self) -> None:
        registry = build_default_registry()
        for name in (
            "list-orgs", "list-projects", "list-clusters", "get-cluster",
            "list-alerts", "list-db-users", "list-access-list",
            "performance-advisor",
        ):
            assert name in registry, f"missing Atlas tool: {name}"


# --------------------------------------------------------------------------- #
# Signature translation: Pydantic model fields → inspect.Parameter list
# --------------------------------------------------------------------------- #
class TestParamsFromInputModel:
    def test_required_field_has_no_default(self) -> None:
        from mongodb_mcp_py.tools.list_collections import ListCollectionsInput

        params = _params_from_input_model(ListCollectionsInput)
        by_name = {p.name: p for p in params}
        assert by_name["database"].default is inspect.Parameter.empty

    def test_optional_field_carries_declared_default(self) -> None:
        from mongodb_mcp_py.tools.collection_schema import CollectionSchemaInput

        params = _params_from_input_model(CollectionSchemaInput)
        by_name = {p.name: p for p in params}
        assert by_name["sample_size"].default == 100

    def test_default_factory_field_gets_factory_result(self) -> None:
        """``filter`` on count uses ``default_factory=dict``."""
        from mongodb_mcp_py.tools.count import CountInput

        params = _params_from_input_model(CountInput)
        by_name = {p.name: p for p in params}
        assert by_name["filter"].default == {}

    def test_all_parameters_are_keyword_only(self) -> None:
        from mongodb_mcp_py.tools.find import FindInput

        params = _params_from_input_model(FindInput)
        for p in params:
            assert p.kind is inspect.Parameter.KEYWORD_ONLY

    def test_empty_input_model_has_no_parameters(self) -> None:
        """list-databases takes no arguments."""
        from mongodb_mcp_py.tools.list_databases import ListDatabasesInput

        assert _params_from_input_model(ListDatabasesInput) == []


# --------------------------------------------------------------------------- #
# _build_callable: wraps a Tool as a FastMCP-introspectable function
# --------------------------------------------------------------------------- #
class TestBuildCallable:
    def test_callable_signature_mirrors_input_model(
        self, settings: Settings,
    ) -> None:
        from mongodb_mcp_py.tools.find import find

        registry = ToolRegistry()
        registry.register(find)
        fn = _build_callable(find, settings, registry)
        sig = inspect.signature(fn)
        # find's input model has: database, collection, filter, projection,
        # sort, limit, skip.
        assert set(sig.parameters) == {
            "database", "collection", "filter", "projection",
            "sort", "limit", "skip",
        }
        assert sig.return_annotation is str

    def test_callable_name_is_python_identifier(
        self, settings: Settings,
    ) -> None:
        """``-`` becomes ``_`` in __name__ so Python's introspection works,
        but the MCP-side name (passed to Tool.from_function) stays kebab."""
        from mongodb_mcp_py.tools.list_databases import list_databases as ld

        registry = ToolRegistry()
        registry.register(ld)
        fn = _build_callable(ld, settings, registry)
        assert "-" not in fn.__name__
        assert fn.__name__ == "list_databases"

    def test_calling_the_wrapper_dispatches_through_run_tool(
        self, settings: Settings, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Stub MongoClient inside the session module so calling list_databases
        # doesn't try to connect to a real Mongo.
        factory = MagicMock(name="MongoClientFactory")
        factory.return_value = MagicMock(name="MongoClientInstance")
        factory.return_value.list_database_names.return_value = ["admin", "appdb"]
        monkeypatch.setattr(
            "mongodb_mcp_py.session.session.MongoClient", factory,
        )

        registry = ToolRegistry()
        registry.register(list_databases)
        fn = _build_callable(list_databases, settings, registry)
        result = fn()  # list_databases takes no args
        # The wrapped value travels through wrap_untrusted_data.
        assert isinstance(result, str)
        assert "<UNTRUSTED_DATA_" in result
        assert '"admin"' in result and '"appdb"' in result


# --------------------------------------------------------------------------- #
# build_fastmcp_server: end-to-end
# --------------------------------------------------------------------------- #
class TestBuildFastmcpServer:
    def test_returns_fastmcp_instance(self, settings: Settings) -> None:
        from fastmcp import FastMCP

        server = build_fastmcp_server(settings, build_default_registry())
        assert isinstance(server, FastMCP)

    def test_registers_all_17_tools_with_kebab_case_names(
        self, settings: Settings,
    ) -> None:
        import asyncio

        server = build_fastmcp_server(settings, build_default_registry())
        tools = asyncio.run(server.list_tools(run_middleware=False))
        names = {t.name for t in tools}
        # Spot-check both groups; full enumeration in TestDefaultRegistry.
        assert "list-databases" in names
        assert "find" in names
        assert "list-orgs" in names
        assert "performance-advisor" in names
        assert len(names) == 17

    def test_server_has_configured_name(self, settings: Settings) -> None:
        server = build_fastmcp_server(
            settings, build_default_registry(), name="custom-name",
        )
        assert server.name == "custom-name"


# --------------------------------------------------------------------------- #
# OAuth wiring (Phase 7 slice 2)
# --------------------------------------------------------------------------- #
@pytest.fixture
def oauth_settings(
    clean_env: None,
    valid_x509_uri: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Settings:
    """Settings with OAuth issuer + audience configured."""
    monkeypatch.setenv("MDB_MCP_CONNECTION_STRING", valid_x509_uri)
    monkeypatch.setenv("MDB_MCP_TRANSPORT", "stdio")
    monkeypatch.setenv("MDB_MCP_OAUTH_ISSUER", "https://login.example.com")
    monkeypatch.setenv("MDB_MCP_OAUTH_AUDIENCE", "mongodb-mcp")
    return Settings()


class TestParseScopes:
    def test_single_scope(self) -> None:
        assert _parse_scopes("mcp:read") == ["mcp:read"]

    def test_comma_separated_multiple(self) -> None:
        assert _parse_scopes("mcp:read,mcp:write") == ["mcp:read", "mcp:write"]

    def test_whitespace_trimmed(self) -> None:
        assert _parse_scopes(" mcp:read , mcp:write ") == ["mcp:read", "mcp:write"]

    def test_empty_entries_dropped(self) -> None:
        assert _parse_scopes("mcp:read,,mcp:write") == ["mcp:read", "mcp:write"]

    def test_empty_string_returns_empty_list(self) -> None:
        assert _parse_scopes("") == []


class TestOauthProvider:
    def test_returns_none_when_issuer_unset(self, settings: Settings) -> None:
        assert _build_oauth_provider(settings) is None

    def test_constructs_jwt_verifier_when_configured(
        self, oauth_settings: Settings,
    ) -> None:
        from fastmcp.server.auth.providers.jwt import JWTVerifier

        provider = _build_oauth_provider(oauth_settings)
        assert isinstance(provider, JWTVerifier)


class TestAuthCheckForOperationType:
    def test_read_op_returns_an_auth_check(
        self, oauth_settings: Settings,
    ) -> None:
        check = _build_auth_check_for_operation_type("read", oauth_settings)
        assert callable(check)

    def test_metadata_op_returns_an_auth_check(
        self, oauth_settings: Settings,
    ) -> None:
        check = _build_auth_check_for_operation_type("metadata", oauth_settings)
        assert callable(check)

    def test_unknown_op_returns_none(
        self, oauth_settings: Settings,
    ) -> None:
        assert (
            _build_auth_check_for_operation_type("bogus", oauth_settings) is None
        )

    def test_read_check_requires_read_scope(
        self,
        oauth_settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Run the produced AuthCheck against a synthetic token and verify it
        rejects when mcp:read isn't present in the scopes."""
        from fastmcp.server.auth import AccessToken, AuthContext

        check = _build_auth_check_for_operation_type("read", oauth_settings)
        assert check is not None

        component = MagicMock(name="Tool")
        # Mock AccessToken — only .scopes is consulted by require_scopes.
        with_scopes = lambda *s: MagicMock(spec=AccessToken, scopes=list(s))

        # Missing mcp:read → False.
        ctx_no_scope = AuthContext(token=with_scopes("mcp:metadata"), component=component)
        assert check(ctx_no_scope) is False
        # Has mcp:read → True.
        ctx_has_scope = AuthContext(token=with_scopes("mcp:read"), component=component)
        assert check(ctx_has_scope) is True
        # No token → False.
        ctx_no_token = AuthContext(token=None, component=component)
        assert check(ctx_no_token) is False


class TestBuildFastmcpServerWithAuth:
    def test_server_auth_is_none_when_oauth_unset(
        self, settings: Settings,
    ) -> None:
        server = build_fastmcp_server(settings, build_default_registry())
        assert server.auth is None

    def test_server_auth_is_jwt_verifier_when_oauth_configured(
        self, oauth_settings: Settings,
    ) -> None:
        from fastmcp.server.auth.providers.jwt import JWTVerifier

        server = build_fastmcp_server(
            oauth_settings, build_default_registry(),
        )
        assert isinstance(server.auth, JWTVerifier)

    def test_tools_have_auth_check_when_oauth_configured(
        self, oauth_settings: Settings,
    ) -> None:
        """Every registered tool should carry an AuthCheck."""
        import asyncio

        server = build_fastmcp_server(
            oauth_settings, build_default_registry(),
        )
        tools = asyncio.run(server.list_tools(run_middleware=False))
        for tool in tools:
            assert tool.auth is not None, f"{tool.name} has no auth check"

    def test_tools_have_no_auth_check_when_oauth_unset(
        self, settings: Settings,
    ) -> None:
        """Without OAuth, attaching a check would deny every dev call on a
        missing token."""
        import asyncio

        server = build_fastmcp_server(settings, build_default_registry())
        tools = asyncio.run(server.list_tools(run_middleware=False))
        for tool in tools:
            assert tool.auth is None, f"{tool.name} has a dangling auth check"
