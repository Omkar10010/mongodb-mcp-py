"""Metadata-tool unit tests (Phase 5 wave 1).

Covers the four metadata tools (list-collections, collection-indexes,
db-stats, collection-schema) plus the Session extension that surfaces
``max_time_ms`` / ``max_documents_per_query`` / ``max_response_bytes`` to
tools. Mongo is mocked via ``MagicMock`` throughout; the testcontainers
counterpart lives in ``tests/integration/test_metadata_tools_e2e.py``.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from mongodb_mcp_py.config.settings import Settings
from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools import Tool, ToolRegistry, run_tool
from mongodb_mcp_py.tools.collection_indexes import (
    CollectionIndexesInput,
    collection_indexes,
)
from mongodb_mcp_py.tools.collection_schema import (
    CollectionSchemaInput,
    collection_schema,
)
from mongodb_mcp_py.tools.db_stats import DbStatsInput, db_stats
from mongodb_mcp_py.tools.list_collections import (
    ListCollectionsInput,
    list_collections,
)

pytestmark = [pytest.mark.unit, pytest.mark.security]


def _session_with(mock_client: MagicMock) -> Session:
    """Build a session that returns the given MagicMock for ``.mongo``."""
    return Session(
        connection_string="mongodb://test:27017",
        mongo_client=mock_client,
    )


# --------------------------------------------------------------------------- #
# Session query-safety caps
# --------------------------------------------------------------------------- #
class TestSessionQueryCaps:
    def test_default_max_time_ms(self) -> None:
        session = Session(connection_string="mongodb://test:27017")
        assert session.max_time_ms == 10_000

    def test_default_max_documents_per_query(self) -> None:
        session = Session(connection_string="mongodb://test:27017")
        assert session.max_documents_per_query == 1_000

    def test_default_max_response_bytes(self) -> None:
        session = Session(connection_string="mongodb://test:27017")
        assert session.max_response_bytes == 1_048_576

    def test_explicit_override(self) -> None:
        session = Session(
            connection_string="mongodb://test:27017",
            max_time_ms=42,
            max_documents_per_query=5,
            max_response_bytes=1024,
        )
        assert session.max_time_ms == 42
        assert session.max_documents_per_query == 5
        assert session.max_response_bytes == 1024

    def test_from_settings_forwards_caps(self, settings: Settings) -> None:
        with Session.from_settings(settings) as session:
            assert session.max_time_ms == settings.max_time_ms
            assert (
                session.max_documents_per_query == settings.max_documents_per_query
            )
            assert session.max_response_bytes == settings.max_response_bytes


# --------------------------------------------------------------------------- #
# list-collections
# --------------------------------------------------------------------------- #
class TestListCollections:
    def test_is_a_tool_instance(self) -> None:
        assert isinstance(list_collections, Tool)
        assert list_collections.name == "list-collections"
        assert list_collections.operation_type == "metadata"
        assert list_collections.input_model is ListCollectionsInput

    def test_input_requires_database(self) -> None:
        with pytest.raises(ValidationError):
            ListCollectionsInput.model_validate({})

    def test_input_rejects_empty_database(self) -> None:
        with pytest.raises(ValidationError):
            ListCollectionsInput.model_validate({"database": ""})

    def test_input_rejects_extra_kwarg(self) -> None:
        with pytest.raises(ValidationError):
            ListCollectionsInput.model_validate(
                {"database": "appdb", "extra": "field"}
            )

    def test_returns_collection_names_for_database(self) -> None:
        mongo = MagicMock()
        mongo.__getitem__.return_value.list_collection_names.return_value = [
            "users", "events",
        ]
        with _session_with(mongo) as session:
            result = list_collections(session, database="appdb")
        mongo.__getitem__.assert_called_with("appdb")
        mongo.__getitem__.return_value.list_collection_names.assert_called_once_with()
        assert result == ["users", "events"]


# --------------------------------------------------------------------------- #
# collection-indexes
# --------------------------------------------------------------------------- #
class TestCollectionIndexes:
    def test_is_a_tool_instance(self) -> None:
        assert isinstance(collection_indexes, Tool)
        assert collection_indexes.name == "collection-indexes"
        assert collection_indexes.operation_type == "metadata"
        assert collection_indexes.input_model is CollectionIndexesInput

    def test_input_requires_database_and_collection(self) -> None:
        with pytest.raises(ValidationError):
            CollectionIndexesInput.model_validate({"database": "appdb"})
        with pytest.raises(ValidationError):
            CollectionIndexesInput.model_validate({"collection": "users"})

    def test_input_rejects_extra_kwarg(self) -> None:
        with pytest.raises(ValidationError):
            CollectionIndexesInput.model_validate(
                {"database": "a", "collection": "b", "extra": "x"}
            )

    def test_returns_index_information(self) -> None:
        mongo = MagicMock()
        coll = mongo.__getitem__.return_value.__getitem__.return_value
        coll.index_information.return_value = {
            "_id_": {"v": 2, "key": [("_id", 1)]},
            "email_1": {"v": 2, "key": [("email", 1)], "unique": True},
        }
        with _session_with(mongo) as session:
            result = collection_indexes(
                session, database="appdb", collection="users"
            )
        assert "_id_" in result
        assert result["email_1"]["unique"] is True
        coll.index_information.assert_called_once_with()


# --------------------------------------------------------------------------- #
# db-stats
# --------------------------------------------------------------------------- #
class TestDbStats:
    def test_is_a_tool_instance(self) -> None:
        assert isinstance(db_stats, Tool)
        assert db_stats.name == "db-stats"
        assert db_stats.operation_type == "metadata"
        assert db_stats.input_model is DbStatsInput

    def test_input_validation(self) -> None:
        DbStatsInput.model_validate({"database": "appdb"})
        with pytest.raises(ValidationError):
            DbStatsInput.model_validate({})
        with pytest.raises(ValidationError):
            DbStatsInput.model_validate({"database": "appdb", "extra": "x"})

    def test_passes_max_time_ms_to_command(self) -> None:
        """AC-S05: the dbStats command must carry the session's maxTimeMS."""
        mongo = MagicMock()
        db = mongo.__getitem__.return_value
        db.command.return_value = {"db": "appdb", "collections": 7, "dataSize": 1234}
        with Session(
            connection_string="mongodb://test:27017",
            mongo_client=mongo,
            max_time_ms=4242,
        ) as session:
            result = db_stats(session, database="appdb")
        db.command.assert_called_once_with("dbStats", maxTimeMS=4242)
        assert result["collections"] == 7


# --------------------------------------------------------------------------- #
# collection-schema
# --------------------------------------------------------------------------- #
class TestCollectionSchema:
    def test_is_a_tool_instance(self) -> None:
        assert isinstance(collection_schema, Tool)
        assert collection_schema.name == "collection-schema"
        assert collection_schema.operation_type == "metadata"

    def test_input_defaults_sample_size_to_100(self) -> None:
        m = CollectionSchemaInput.model_validate(
            {"database": "appdb", "collection": "users"}
        )
        assert m.sample_size == 100

    def test_input_rejects_zero_and_oversize_sample(self) -> None:
        with pytest.raises(ValidationError):
            CollectionSchemaInput.model_validate(
                {"database": "a", "collection": "b", "sample_size": 0}
            )
        with pytest.raises(ValidationError):
            CollectionSchemaInput.model_validate(
                {"database": "a", "collection": "b", "sample_size": 10_001}
            )

    def test_aggregates_with_sample_and_maxtimems(self) -> None:
        mongo = MagicMock()
        coll = mongo.__getitem__.return_value.__getitem__.return_value
        coll.aggregate.return_value = iter([
            {"_id": 1, "name": "alice", "age": 30},
            {"_id": 2, "name": "bob", "age": 25, "email": "b@x.com"},
            {"_id": 3, "name": "carol"},
        ])
        with Session(
            connection_string="mongodb://test:27017",
            mongo_client=mongo,
            max_time_ms=5555,
        ) as session:
            result = collection_schema(
                session, database="appdb", collection="users", sample_size=50,
            )
        coll.aggregate.assert_called_once_with(
            [{"$sample": {"size": 50}}], maxTimeMS=5555,
        )
        assert result["sample_size"] == 3
        assert result["fields"]["name"]["count"] == 3
        assert result["fields"]["name"]["types"] == ["str"]
        assert result["fields"]["email"]["count"] == 1
        # age is int across all sampled docs that have it.
        assert result["fields"]["age"]["count"] == 2

    def test_handles_mixed_types_in_one_field(self) -> None:
        mongo = MagicMock()
        coll = mongo.__getitem__.return_value.__getitem__.return_value
        coll.aggregate.return_value = iter([
            {"x": 1},
            {"x": "two"},
            {"x": 3.14},
        ])
        with _session_with(mongo) as session:
            result = collection_schema(
                session, database="a", collection="b",
            )
        assert set(result["fields"]["x"]["types"]) == {"int", "str", "float"}


# --------------------------------------------------------------------------- #
# Registry registration smoke test for all four
# --------------------------------------------------------------------------- #
def test_all_metadata_tools_register() -> None:
    registry = ToolRegistry()
    for tool in [list_collections, collection_indexes, db_stats, collection_schema]:
        registry.register(tool)
    assert len(registry) == 4
    assert "list-collections" in registry
    assert "collection-indexes" in registry
    assert "db-stats" in registry
    assert "collection-schema" in registry


# --------------------------------------------------------------------------- #
# End-to-end through run_tool: AC-S08 envelope wraps the metadata output
# --------------------------------------------------------------------------- #
def test_run_tool_wraps_metadata_output() -> None:
    mongo = MagicMock()
    mongo.__getitem__.return_value.list_collection_names.return_value = [
        "users", "events", "orders",
    ]
    registry = ToolRegistry()
    registry.register(list_collections)
    with _session_with(mongo) as session:
        out = run_tool(
            registry=registry,
            session=session,
            tool_name="list-collections",
            args={"database": "appdb"},
        )
    assert isinstance(out, str)
    assert "<UNTRUSTED_DATA_" in out
    assert '"users"' in out and '"events"' in out and '"orders"' in out
