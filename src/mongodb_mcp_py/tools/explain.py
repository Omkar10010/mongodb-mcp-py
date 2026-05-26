"""``explain`` — metadata tool.

Returns the query planner's plan for a candidate ``find`` against a
collection. The default verbosity (``queryPlanner``) does NOT execute the
query — it only describes the plan, the index it would use, and the
estimated cost. Higher verbosities (``executionStats``,
``allPlansExecution``) execute the candidate plan(s) and add timing data.

Aggregate-explain is intentionally not in this slice; it lands alongside
the ``aggregate`` tool itself so the input shape stays consistent.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._tool import Tool


class ExplainInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(..., min_length=1, max_length=128)
    collection: str = Field(..., min_length=1, max_length=128)
    filter: dict[str, Any] = Field(default_factory=dict)
    projection: dict[str, Any] | None = Field(default=None)
    sort: dict[str, Any] | None = Field(default=None)
    limit: int | None = Field(default=None, ge=1)
    verbosity: Literal[
        "queryPlanner", "executionStats", "allPlansExecution"
    ] = "queryPlanner"


def _run(session: Session, args: ExplainInput) -> dict[str, Any]:
    db = session.mongo[args.database]
    find_target: dict[str, Any] = {
        "find": args.collection,
        "filter": args.filter,
    }
    if args.projection is not None:
        find_target["projection"] = args.projection
    if args.sort is not None:
        find_target["sort"] = args.sort
    if args.limit is not None:
        find_target["limit"] = args.limit

    result = db.command(
        "explain",
        find_target,
        verbosity=args.verbosity,
        maxTimeMS=session.max_time_ms,
    )
    return dict(result)


explain = Tool(
    name="explain",
    operation_type="metadata",
    input_model=ExplainInput,
    fn=_run,
)
