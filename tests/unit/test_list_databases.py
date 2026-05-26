"""list-databases tool tests (AC-F1, AC-F2, AC-S02, Phase 4).

Unit-level — uses an injected MagicMock MongoClient instead of a real one.
The testcontainers integration test that verifies real MongoDB behavior lands
in Phase 4 Slice B.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools import Tool, ToolRegistry, run_tool
from mongodb_mcp_py.tools.list_databases import (
    ListDatabasesInput,
    list_databases,
)

pytestmark = [pytest.mark.unit, pytest.mark.security]


# --------------------------------------------------------------------------- #
# Tool metadata
# --------------------------------------------------------------------------- #
class TestToolMetadata:
    def test_is_a_tool_instance(self) -> None:
        assert isinstance(list_databases, Tool)

    def test_name_is_list_databases(self) -> None:
        assert list_databases.name == "list-databases"

    def test_operation_type_is_metadata(self) -> None:
        assert list_databases.operation_type == "metadata"

    def test_input_model_is_attached(self) -> None:
        assert list_databases.input_model is ListDatabasesInput


# --------------------------------------------------------------------------- #
# Input model (AC-F2: Pydantic v2 validates all tool inputs)
# --------------------------------------------------------------------------- #
class TestInputModel:
    def test_no_args_validates(self) -> None:
        ListDatabasesInput.model_validate({})

    def test_extra_kwarg_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            ListDatabasesInput.model_validate({"unexpected": "field"})


# --------------------------------------------------------------------------- #
# Call path: tool gets a session, returns list_database_names() output
# --------------------------------------------------------------------------- #
class TestToolDispatch:
    def test_returns_what_mongo_returns(self) -> None:
        mock_client = MagicMock(name="MongoClient")
        mock_client.list_database_names.return_value = [
            "admin", "config", "local", "appdb",
        ]
        with Session(
            connection_string="mongodb://test:27017",
            mongo_client=mock_client,
        ) as session:
            result = list_databases(session)
        assert result == ["admin", "config", "local", "appdb"]
        mock_client.list_database_names.assert_called_once_with()

    def test_validation_error_on_extra_kwarg(self) -> None:
        mock_client = MagicMock()
        with Session(
            connection_string="mongodb://test:27017",
            mongo_client=mock_client,
        ) as session:
            with pytest.raises(ValidationError):
                list_databases(session, unexpected="x")
        mock_client.list_database_names.assert_not_called()


# --------------------------------------------------------------------------- #
# End-to-end through run_tool (AC-S08 envelope around AC-F1 tool)
# --------------------------------------------------------------------------- #
class TestRunTool:
    def test_run_tool_returns_wrapped_output(self) -> None:
        mock_client = MagicMock(name="MongoClient")
        mock_client.list_database_names.return_value = ["admin", "appdb"]
        registry = ToolRegistry()
        registry.register(list_databases)
        with Session(
            connection_string="mongodb://test:27017",
            mongo_client=mock_client,
            request_id="rt-1",
        ) as session:
            out = run_tool(
                registry=registry,
                session=session,
                tool_name="list-databases",
            )
        # Wrapped through wrap_untrusted_data → string with the tag pair.
        assert isinstance(out, str)
        assert "<UNTRUSTED_DATA_" in out
        assert "</UNTRUSTED_DATA_" in out
        # The JSON-encoded payload should contain the database names.
        assert '"admin"' in out
        assert '"appdb"' in out

    def test_run_tool_rejects_extra_kwarg(self) -> None:
        mock_client = MagicMock(name="MongoClient")
        registry = ToolRegistry()
        registry.register(list_databases)
        with Session(
            connection_string="mongodb://test:27017",
            mongo_client=mock_client,
        ) as session:
            with pytest.raises(ValidationError):
                run_tool(
                    registry=registry,
                    session=session,
                    tool_name="list-databases",
                    args={"unexpected": 1},
                )

    def test_registers_into_a_registry(self) -> None:
        """list-databases is a 'metadata' op → registers cleanly under the
        same guard that rejects forbidden operation_types."""
        registry = ToolRegistry()
        registry.register(list_databases)
        assert "list-databases" in registry
        assert registry.get("list-databases") is list_databases
