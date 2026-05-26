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
    _build_callable,
    _params_from_input_model,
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
