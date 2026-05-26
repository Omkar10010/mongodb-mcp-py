"""Unit tests for count + explain tools (Phase 5 wave 3)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools import Tool, ToolRegistry
from mongodb_mcp_py.tools.count import CountInput, count
from mongodb_mcp_py.tools.explain import ExplainInput, explain

pytestmark = [pytest.mark.unit, pytest.mark.security]


def _session_with(mock_client: MagicMock, **kw: Any) -> Session:
    return Session(
        connection_string="mongodb://test:27017",
        mongo_client=mock_client,
        **kw,
    )


# --------------------------------------------------------------------------- #
# count
# --------------------------------------------------------------------------- #
class TestCountTool:
    def test_is_a_tool_instance(self) -> None:
        assert isinstance(count, Tool)
        assert count.name == "count"
        assert count.operation_type == "read"
        assert count.input_model is CountInput

    def test_input_defaults_filter_to_empty_dict(self) -> None:
        m = CountInput.model_validate(
            {"database": "appdb", "collection": "users"}
        )
        assert m.filter == {}

    def test_input_rejects_extra_kwarg(self) -> None:
        with pytest.raises(ValidationError):
            CountInput.model_validate(
                {"database": "a", "collection": "b", "extra": "x"}
            )

    def test_input_rejects_missing_collection(self) -> None:
        with pytest.raises(ValidationError):
            CountInput.model_validate({"database": "appdb"})

    def test_calls_count_documents_with_filter_and_maxtimems(self) -> None:
        mongo = MagicMock()
        coll = mongo.__getitem__.return_value.__getitem__.return_value
        coll.count_documents.return_value = 42
        with _session_with(mongo, max_time_ms=3333) as session:
            result = count(
                session,
                database="appdb",
                collection="users",
                filter={"age": {"$gt": 18}},
            )
        coll.count_documents.assert_called_once_with(
            {"age": {"$gt": 18}}, maxTimeMS=3333,
        )
        assert result == 42

    def test_default_filter_counts_all(self) -> None:
        mongo = MagicMock()
        coll = mongo.__getitem__.return_value.__getitem__.return_value
        coll.count_documents.return_value = 100
        with _session_with(mongo) as session:
            count(session, database="a", collection="b")
        # Filter defaults to {} — count all docs.
        args, kwargs = coll.count_documents.call_args
        assert args[0] == {}


# --------------------------------------------------------------------------- #
# explain
# --------------------------------------------------------------------------- #
class TestExplainTool:
    def test_is_a_tool_instance(self) -> None:
        assert isinstance(explain, Tool)
        assert explain.name == "explain"
        assert explain.operation_type == "metadata"
        assert explain.input_model is ExplainInput

    def test_input_defaults(self) -> None:
        m = ExplainInput.model_validate(
            {"database": "appdb", "collection": "users"}
        )
        assert m.filter == {}
        assert m.projection is None
        assert m.sort is None
        assert m.limit is None
        assert m.verbosity == "queryPlanner"

    def test_input_rejects_invalid_verbosity(self) -> None:
        with pytest.raises(ValidationError):
            ExplainInput.model_validate(
                {"database": "a", "collection": "b", "verbosity": "loud"}
            )

    def test_input_rejects_zero_limit(self) -> None:
        with pytest.raises(ValidationError):
            ExplainInput.model_validate(
                {"database": "a", "collection": "b", "limit": 0}
            )

    def test_input_rejects_extra_kwarg(self) -> None:
        with pytest.raises(ValidationError):
            ExplainInput.model_validate(
                {"database": "a", "collection": "b", "extra": "x"}
            )

    def test_builds_find_explain_command(self) -> None:
        """db.command("explain", {"find": coll, "filter": ...}, verbosity, maxTimeMS)."""
        mongo = MagicMock()
        db = mongo.__getitem__.return_value
        db.command.return_value = {"queryPlanner": {"winningPlan": {}}}
        with _session_with(mongo, max_time_ms=7777) as session:
            result = explain(
                session,
                database="appdb",
                collection="users",
                filter={"age": {"$gt": 30}},
            )
        db.command.assert_called_once_with(
            "explain",
            {"find": "users", "filter": {"age": {"$gt": 30}}},
            verbosity="queryPlanner",
            maxTimeMS=7777,
        )
        assert "queryPlanner" in result

    def test_includes_optional_find_args_when_provided(self) -> None:
        mongo = MagicMock()
        db = mongo.__getitem__.return_value
        db.command.return_value = {}
        with _session_with(mongo) as session:
            explain(
                session,
                database="appdb",
                collection="users",
                filter={"x": 1},
                projection={"name": 1, "_id": 0},
                sort={"name": 1},
                limit=10,
                verbosity="executionStats",
            )
        _, kwargs = db.command.call_args
        # The second positional is the find_target dict.
        args, _ = db.command.call_args
        assert args[0] == "explain"
        find_target = args[1]
        assert find_target == {
            "find": "users",
            "filter": {"x": 1},
            "projection": {"name": 1, "_id": 0},
            "sort": {"name": 1},
            "limit": 10,
        }
        assert kwargs["verbosity"] == "executionStats"


# --------------------------------------------------------------------------- #
# Registry registration
# --------------------------------------------------------------------------- #
def test_both_tools_register_through_the_guard() -> None:
    registry = ToolRegistry()
    registry.register(count)
    registry.register(explain)
    assert "count" in registry
    assert "explain" in registry
    assert registry.get("count").operation_type == "read"
    assert registry.get("explain").operation_type == "metadata"
