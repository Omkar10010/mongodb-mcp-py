"""Unit tests for find + aggregate tools (Phase 5 wave 4).

Uses a tiny FakeFindCursor stub for the fluent PyMongo cursor API
(sort/skip/max_time_ms/limit each return self). Aggregate's cursor is
just an iterable so a vanilla ``iter([...])`` is enough.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools import Tool, ToolRegistry
from mongodb_mcp_py.tools.aggregate import AggregateInput, aggregate
from mongodb_mcp_py.tools.find import FindInput, find

pytestmark = [pytest.mark.unit, pytest.mark.security]


class FakeFindCursor:
    """Stand-in for ``pymongo.cursor.Cursor``.

    Records the order and args of fluent calls in ``self.calls`` so tests
    can assert on the chain. ``limit(n)`` actually truncates the underlying
    doc list so collect_capped sees what Mongo would have returned.
    """

    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = list(docs)
        self.calls: list[tuple[str, Any]] = []

    def sort(self, spec: list[tuple[str, int]]) -> "FakeFindCursor":
        self.calls.append(("sort", spec))
        return self

    def skip(self, n: int) -> "FakeFindCursor":
        self.calls.append(("skip", n))
        return self

    def max_time_ms(self, ms: int) -> "FakeFindCursor":
        self.calls.append(("max_time_ms", ms))
        return self

    def limit(self, n: int) -> "FakeFindCursor":
        self.calls.append(("limit", n))
        self._docs = self._docs[:n]
        return self

    def __iter__(self) -> Any:
        return iter(self._docs)


def _coll_with_find_cursor(cursor: FakeFindCursor) -> MagicMock:
    """Mongo mock whose [db][coll].find(...) returns the given cursor."""
    mongo = MagicMock()
    coll = mongo.__getitem__.return_value.__getitem__.return_value
    coll.find.return_value = cursor
    return mongo


def _session(mongo: MagicMock, **caps: Any) -> Session:
    return Session(
        connection_string="mongodb://test:27017",
        mongo_client=mongo,
        **caps,
    )


# --------------------------------------------------------------------------- #
# find — input validation
# --------------------------------------------------------------------------- #
class TestFindInput:
    def test_defaults(self) -> None:
        m = FindInput.model_validate(
            {"database": "db", "collection": "c"}
        )
        assert m.filter == {}
        assert m.projection is None
        assert m.sort is None
        assert m.limit is None
        assert m.skip is None

    def test_rejects_extra_kwarg(self) -> None:
        with pytest.raises(ValidationError):
            FindInput.model_validate(
                {"database": "db", "collection": "c", "extra": "x"}
            )

    def test_rejects_zero_limit(self) -> None:
        with pytest.raises(ValidationError):
            FindInput.model_validate(
                {"database": "db", "collection": "c", "limit": 0}
            )

    def test_rejects_negative_skip(self) -> None:
        with pytest.raises(ValidationError):
            FindInput.model_validate(
                {"database": "db", "collection": "c", "skip": -1}
            )

    def test_rejects_sort_direction_other_than_plus_or_minus_one(self) -> None:
        with pytest.raises(ValidationError) as ei:
            FindInput.model_validate(
                {"database": "db", "collection": "c", "sort": {"name": 2}}
            )
        assert "must be 1 or -1" in str(ei.value)


# --------------------------------------------------------------------------- #
# find — call shape and cap behavior
# --------------------------------------------------------------------------- #
class TestFindCallShape:
    def test_chain_order_is_sort_skip_maxtimems_limit(self) -> None:
        cursor = FakeFindCursor([])
        mongo = _coll_with_find_cursor(cursor)
        with _session(mongo, max_time_ms=8888) as session:
            find(
                session,
                database="db",
                collection="c",
                sort={"name": 1, "age": -1},
                skip=10,
                limit=5,
            )
        methods = [name for name, _ in cursor.calls]
        assert methods == ["sort", "skip", "max_time_ms", "limit"]
        assert cursor.calls[0] == ("sort", [("name", 1), ("age", -1)])
        assert cursor.calls[1] == ("skip", 10)
        assert cursor.calls[2] == ("max_time_ms", 8888)
        # cap+1 — collect_capped uses the +1 to detect overflow.
        assert cursor.calls[3] == ("limit", 5 + 1)

    def test_no_sort_no_skip_when_not_provided(self) -> None:
        cursor = FakeFindCursor([])
        mongo = _coll_with_find_cursor(cursor)
        with _session(mongo) as session:
            find(session, database="db", collection="c")
        methods = [name for name, _ in cursor.calls]
        assert methods == ["max_time_ms", "limit"]

    def test_effective_cap_uses_session_when_user_limit_is_higher(self) -> None:
        cursor = FakeFindCursor([])
        mongo = _coll_with_find_cursor(cursor)
        with _session(mongo, max_documents_per_query=3) as session:
            find(
                session, database="db", collection="c", limit=100,
            )
        # User asked for 100, session cap is 3; effective=3, request cap+1=4.
        assert cursor.calls[-1] == ("limit", 4)

    def test_effective_cap_uses_user_limit_when_lower(self) -> None:
        cursor = FakeFindCursor([])
        mongo = _coll_with_find_cursor(cursor)
        with _session(mongo, max_documents_per_query=100) as session:
            find(
                session, database="db", collection="c", limit=5,
            )
        assert cursor.calls[-1] == ("limit", 6)

    def test_filter_and_projection_passed_to_find(self) -> None:
        cursor = FakeFindCursor([])
        mongo = _coll_with_find_cursor(cursor)
        coll = mongo.__getitem__.return_value.__getitem__.return_value
        with _session(mongo) as session:
            find(
                session,
                database="db", collection="c",
                filter={"age": {"$gt": 18}},
                projection={"name": 1, "_id": 0},
            )
        coll.find.assert_called_once_with(
            {"age": {"$gt": 18}}, {"name": 1, "_id": 0},
        )


# --------------------------------------------------------------------------- #
# find — truncation
# --------------------------------------------------------------------------- #
class TestFindTruncation:
    def test_no_truncation_when_under_caps(self) -> None:
        cursor = FakeFindCursor([{"_id": i} for i in range(3)])
        mongo = _coll_with_find_cursor(cursor)
        with _session(mongo, max_documents_per_query=10) as session:
            result = find(session, database="db", collection="c")
        assert result["count"] == 3
        assert result["truncated"] is False
        assert len(result["documents"]) == 3

    def test_doc_cap_triggers_truncation(self) -> None:
        # 10 docs available; session cap is 3 → truncate at 3.
        cursor = FakeFindCursor([{"_id": i} for i in range(10)])
        mongo = _coll_with_find_cursor(cursor)
        with _session(mongo, max_documents_per_query=3) as session:
            result = find(session, database="db", collection="c")
        assert result["count"] == 3
        assert result["truncated"] is True

    def test_byte_cap_triggers_truncation(self) -> None:
        # 10 docs; very low byte cap kicks in before doc cap.
        cursor = FakeFindCursor([{"_id": i, "data": "x" * 50} for i in range(10)])
        mongo = _coll_with_find_cursor(cursor)
        with _session(mongo, max_response_bytes=80) as session:
            result = find(session, database="db", collection="c")
        assert result["truncated"] is True
        # At least one doc should still fit (the first is ~64 bytes encoded).
        assert 0 <= result["count"] < 10


# --------------------------------------------------------------------------- #
# aggregate — input validation
# --------------------------------------------------------------------------- #
class TestAggregateInput:
    def test_defaults(self) -> None:
        m = AggregateInput.model_validate(
            {"database": "db", "collection": "c"}
        )
        assert m.pipeline == []
        assert m.limit is None

    def test_rejects_dollar_out_stage(self) -> None:
        with pytest.raises(ValidationError) as ei:
            AggregateInput.model_validate(
                {
                    "database": "db", "collection": "c",
                    "pipeline": [{"$match": {"x": 1}}, {"$out": "newcoll"}],
                }
            )
        assert "$out" in str(ei.value)
        assert "writes to the database" in str(ei.value)

    def test_rejects_dollar_merge_stage(self) -> None:
        with pytest.raises(ValidationError) as ei:
            AggregateInput.model_validate(
                {
                    "database": "db", "collection": "c",
                    "pipeline": [{"$merge": {"into": "target"}}],
                }
            )
        assert "$merge" in str(ei.value)

    def test_allows_read_only_stages(self) -> None:
        m = AggregateInput.model_validate(
            {
                "database": "db", "collection": "c",
                "pipeline": [
                    {"$match": {"x": 1}},
                    {"$group": {"_id": "$y", "count": {"$sum": 1}}},
                    {"$sort": {"count": -1}},
                    {"$limit": 5},
                ],
            }
        )
        assert len(m.pipeline) == 4


# --------------------------------------------------------------------------- #
# aggregate — call shape
# --------------------------------------------------------------------------- #
class TestAggregateCallShape:
    def test_appends_limit_cap_plus_one_and_passes_maxtimems(self) -> None:
        mongo = MagicMock()
        coll = mongo.__getitem__.return_value.__getitem__.return_value
        coll.aggregate.return_value = iter([{"a": 1}])
        with _session(
            mongo, max_documents_per_query=100, max_time_ms=4242,
        ) as session:
            aggregate(
                session,
                database="db",
                collection="c",
                pipeline=[{"$match": {"x": 1}}],
            )
        args, kwargs = coll.aggregate.call_args
        sent_pipeline = args[0]
        assert sent_pipeline == [
            {"$match": {"x": 1}},
            {"$limit": 101},
        ]
        assert kwargs["maxTimeMS"] == 4242

    def test_user_limit_takes_effect_when_lower_than_session_cap(self) -> None:
        mongo = MagicMock()
        coll = mongo.__getitem__.return_value.__getitem__.return_value
        coll.aggregate.return_value = iter([])
        with _session(mongo, max_documents_per_query=1000) as session:
            aggregate(
                session, database="db", collection="c",
                pipeline=[],
                limit=10,
            )
        args, _ = coll.aggregate.call_args
        assert args[0][-1] == {"$limit": 11}


# --------------------------------------------------------------------------- #
# aggregate — truncation
# --------------------------------------------------------------------------- #
class TestAggregateTruncation:
    def test_no_truncation_when_under_caps(self) -> None:
        mongo = MagicMock()
        coll = mongo.__getitem__.return_value.__getitem__.return_value
        coll.aggregate.return_value = iter([{"_id": i} for i in range(2)])
        with _session(mongo, max_documents_per_query=10) as session:
            result = aggregate(
                session, database="db", collection="c", pipeline=[],
            )
        assert result["count"] == 2
        assert result["truncated"] is False

    def test_doc_cap_triggers_truncation(self) -> None:
        # Mongo would have returned cap+1 docs; collect_capped stops at cap.
        mongo = MagicMock()
        coll = mongo.__getitem__.return_value.__getitem__.return_value
        coll.aggregate.return_value = iter([{"_id": i} for i in range(4)])
        with _session(mongo, max_documents_per_query=3) as session:
            result = aggregate(
                session, database="db", collection="c", pipeline=[],
            )
        assert result["count"] == 3
        assert result["truncated"] is True


# --------------------------------------------------------------------------- #
# Tool metadata
# --------------------------------------------------------------------------- #
class TestToolMetadata:
    def test_find_metadata(self) -> None:
        assert isinstance(find, Tool)
        assert find.name == "find"
        assert find.operation_type == "read"
        assert find.input_model is FindInput

    def test_aggregate_metadata(self) -> None:
        assert isinstance(aggregate, Tool)
        assert aggregate.name == "aggregate"
        assert aggregate.operation_type == "read"
        assert aggregate.input_model is AggregateInput


def test_both_tools_register_through_the_guard() -> None:
    registry = ToolRegistry()
    registry.register(find)
    registry.register(aggregate)
    assert "find" in registry
    assert "aggregate" in registry
