"""count + explain end-to-end tests (Phase 5 wave 3).

Uses the shared ``seeded_mongo_url`` fixture (3 users in ``test.users``).
"""

from __future__ import annotations

from typing import Any

import pytest
from pymongo import MongoClient

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools import ToolRegistry, run_tool
from mongodb_mcp_py.tools.count import count
from mongodb_mcp_py.tools.explain import explain

pytestmark = [pytest.mark.integration, pytest.mark.security]


@pytest.fixture
def registry() -> ToolRegistry:
    r = ToolRegistry()
    r.register(count)
    r.register(explain)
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


def test_count_all_users(
    seeded_mongo_url: str, registry: ToolRegistry,
) -> None:
    out = _run(
        seeded_mongo_url, registry, "count",
        database="test", collection="users",
    )
    # Seeded 3 docs; wrapped output's payload is the integer 3.
    assert "3" in out


def test_count_with_filter(
    seeded_mongo_url: str, registry: ToolRegistry,
) -> None:
    # alice (30) and carol (28) match age > 27; bob (25) doesn't.
    out = _run(
        seeded_mongo_url, registry, "count",
        database="test", collection="users",
        filter={"age": {"$gt": 27}},
    )
    assert "2" in out


def test_explain_returns_query_planner_section(
    seeded_mongo_url: str, registry: ToolRegistry,
) -> None:
    out = _run(
        seeded_mongo_url, registry, "explain",
        database="test", collection="users",
        filter={"name": "alice"},
    )
    # The default verbosity is queryPlanner, which is the section name in
    # the explain output.
    assert "queryPlanner" in out


def test_explain_execution_stats_verbosity(
    seeded_mongo_url: str, registry: ToolRegistry,
) -> None:
    out = _run(
        seeded_mongo_url, registry, "explain",
        database="test", collection="users",
        filter={"age": {"$gt": 27}},
        verbosity="executionStats",
    )
    # executionStats adds an executionStats key on top of queryPlanner.
    assert "executionStats" in out
