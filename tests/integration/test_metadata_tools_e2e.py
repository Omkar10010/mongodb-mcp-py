"""Metadata-tool end-to-end tests (Phase 5 wave 1).

Spins up a Mongo testcontainer (shared with other integration tests through
the session-scoped fixture), seeds a small ``test`` database with two
collections and an index, then runs each metadata tool through ``run_tool``
and asserts the wrapped output contains the expected payload.

Skipped when Docker isn't available — see ``tests/integration/conftest.py``.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from pymongo import MongoClient

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools import ToolRegistry, run_tool
from mongodb_mcp_py.tools.collection_indexes import collection_indexes
from mongodb_mcp_py.tools.collection_schema import collection_schema
from mongodb_mcp_py.tools.db_stats import db_stats
from mongodb_mcp_py.tools.list_collections import list_collections

pytestmark = [pytest.mark.integration, pytest.mark.security]


@pytest.fixture(scope="session")
def seeded_mongo_url(mongo_container: Any) -> Iterator[str]:
    """Insert a small read-only dataset into the ``test`` database.

    All metadata tools query this database. Cleanup drops the whole DB at
    session end so re-runs don't accumulate duplicate index errors.
    """
    url = mongo_container.get_connection_url()
    client = MongoClient(url)
    try:
        db = client["test"]
        db["users"].insert_many(
            [
                {"name": "alice", "age": 30, "email": "a@x.com"},
                {"name": "bob", "age": 25, "active": True},
                {"name": "carol", "age": 28, "email": "c@x.com"},
            ]
        )
        db["events"].insert_many(
            [{"type": "login"}, {"type": "logout"}]
        )
        db["users"].create_index("email", unique=True, sparse=True)
        yield url
    finally:
        try:
            client.drop_database("test")
        finally:
            client.close()


@pytest.fixture
def registry() -> ToolRegistry:
    r = ToolRegistry()
    r.register(list_collections)
    r.register(collection_indexes)
    r.register(db_stats)
    r.register(collection_schema)
    return r


def _run(
    url: str, registry: ToolRegistry, tool_name: str, **args: Any,
) -> str:
    client = MongoClient(url)
    try:
        with Session(connection_string=url, mongo_client=client) as session:
            return run_tool(
                registry=registry,
                session=session,
                tool_name=tool_name,
                args=args,
            )
    finally:
        client.close()


def test_list_collections_e2e(
    seeded_mongo_url: str, registry: ToolRegistry,
) -> None:
    out = _run(
        seeded_mongo_url, registry, "list-collections", database="test"
    )
    assert '"users"' in out
    assert '"events"' in out


def test_collection_indexes_e2e(
    seeded_mongo_url: str, registry: ToolRegistry,
) -> None:
    out = _run(
        seeded_mongo_url, registry, "collection-indexes",
        database="test", collection="users",
    )
    # _id_ index always present; email_1 is the one we created.
    assert "_id_" in out
    assert "email_1" in out


def test_db_stats_e2e(
    seeded_mongo_url: str, registry: ToolRegistry,
) -> None:
    out = _run(
        seeded_mongo_url, registry, "db-stats", database="test"
    )
    # dbStats output has well-known keys; collections >= 2 because we seeded
    # users + events.
    assert '"db"' in out
    assert '"collections"' in out
    assert '"objects"' in out


def test_collection_schema_e2e(
    seeded_mongo_url: str, registry: ToolRegistry,
) -> None:
    out = _run(
        seeded_mongo_url, registry, "collection-schema",
        database="test", collection="users", sample_size=100,
    )
    assert '"sample_size"' in out
    # The fields we seeded should appear in the inferred schema.
    assert '"name"' in out
    assert '"age"' in out
    # _id is auto-added on insert.
    assert '"_id"' in out
