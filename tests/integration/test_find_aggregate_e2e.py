"""find + aggregate end-to-end tests (Phase 5 wave 4).

Uses the shared ``seeded_mongo_url`` fixture (3 users in ``test.users``).
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from pymongo import MongoClient

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools import ToolRegistry, run_tool
from mongodb_mcp_py.tools.aggregate import aggregate
from mongodb_mcp_py.tools.find import find

pytestmark = [pytest.mark.integration, pytest.mark.security]


@pytest.fixture
def registry() -> ToolRegistry:
    r = ToolRegistry()
    r.register(find)
    r.register(aggregate)
    return r


def _payload(wrapped: str) -> Any:
    """Pull the JSON-encoded body out of a wrap_untrusted_data string and parse."""
    # Body sits between "---\n" and "\n</UNTRUSTED_DATA_..."
    after_sep = wrapped.split("---\n", 1)[1]
    body = after_sep.rsplit("\n</UNTRUSTED_DATA_", 1)[0]
    return json.loads(body)


def _run(
    url: str, registry: ToolRegistry, tool_name: str, **args: Any,
) -> str:
    client = MongoClient(url)
    try:
        with Session(connection_string=url, mongo_client=client) as session:
            return run_tool(
                registry=registry, session=session,
                tool_name=tool_name, args=args,
            )
    finally:
        client.close()


# --------------------------------------------------------------------------- #
# find
# --------------------------------------------------------------------------- #
def test_find_all_users(seeded_mongo_url: str, registry: ToolRegistry) -> None:
    out = _run(
        seeded_mongo_url, registry, "find",
        database="test", collection="users",
    )
    body = _payload(out)
    assert body["count"] == 3
    assert body["truncated"] is False
    assert {doc["name"] for doc in body["documents"]} == {"alice", "bob", "carol"}


def test_find_with_filter_and_projection(
    seeded_mongo_url: str, registry: ToolRegistry,
) -> None:
    out = _run(
        seeded_mongo_url, registry, "find",
        database="test", collection="users",
        filter={"age": {"$gt": 27}},
        projection={"name": 1, "_id": 0},
    )
    body = _payload(out)
    assert body["count"] == 2
    names = {doc["name"] for doc in body["documents"]}
    assert names == {"alice", "carol"}
    # Projection excluded _id, included only name.
    for doc in body["documents"]:
        assert set(doc.keys()) == {"name"}


def test_find_sort_and_limit(
    seeded_mongo_url: str, registry: ToolRegistry,
) -> None:
    out = _run(
        seeded_mongo_url, registry, "find",
        database="test", collection="users",
        sort={"age": 1},
        limit=2,
    )
    body = _payload(out)
    assert body["count"] == 2
    ages = [doc["age"] for doc in body["documents"]]
    assert ages == sorted(ages)
    # Lowest 2 ages: bob (25), carol (28).
    assert ages == [25, 28]


# --------------------------------------------------------------------------- #
# aggregate
# --------------------------------------------------------------------------- #
def test_aggregate_match_and_group(
    seeded_mongo_url: str, registry: ToolRegistry,
) -> None:
    """Count users by whether they have an email field set."""
    out = _run(
        seeded_mongo_url, registry, "aggregate",
        database="test", collection="users",
        pipeline=[
            {
                "$group": {
                    "_id": {"$cond": [{"$ifNull": ["$email", False]}, "yes", "no"]},
                    "count": {"$sum": 1},
                }
            },
            {"$sort": {"_id": 1}},
        ],
    )
    body = _payload(out)
    counts = {doc["_id"]: doc["count"] for doc in body["documents"]}
    # alice + carol have email; bob doesn't.
    assert counts == {"yes": 2, "no": 1}


def test_aggregate_rejects_out_stage(
    seeded_mongo_url: str, registry: ToolRegistry,
) -> None:
    """The pipeline validator must refuse $out — write op in a read-only build."""
    client = MongoClient(seeded_mongo_url)
    try:
        with Session(
            connection_string=seeded_mongo_url, mongo_client=client,
        ) as session:
            with pytest.raises(Exception) as ei:
                run_tool(
                    registry=registry, session=session, tool_name="aggregate",
                    args={
                        "database": "test", "collection": "users",
                        "pipeline": [{"$out": "stolen_data"}],
                    },
                )
        # ValidationError or its message.
        assert re.search(r"\$out", str(ei.value))
    finally:
        client.close()
