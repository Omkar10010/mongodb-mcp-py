"""``aggregate`` — read tool.

Runs an aggregation pipeline against a collection. The pipeline is
validated at the input-model layer to reject the two stages that write
back to the database — ``$out`` and ``$merge`` — keeping this tool
strictly read-only (AC-C1 belt-and-braces on top of the registry's
``operation_type`` gate, which already forbids ``operation_type='update'``
or ``'create'``).

The Session-level caps mirror :mod:`find`: the effective document cap is
``min(user_limit, session.max_documents_per_query)``, the response is
bounded by ``session.max_response_bytes`` (AC-S05), and ``maxTimeMS``
caps the server-side execution time. We append a ``$limit: cap + 1``
stage so Mongo enforces the count server-side and the helper can detect
overflow.
"""

from __future__ import annotations

from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field, field_validator

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._cursor import collect_capped
from mongodb_mcp_py.tools._tool import Tool

# Aggregation stages that WRITE back to the database. Forbidden here even
# though the registry already forbids "update"/"create" operation_types —
# pipelines are user-supplied data, and write stages could otherwise sneak
# through a tool that's declared as "read".
_FORBIDDEN_STAGES: Final[frozenset[str]] = frozenset({"$out", "$merge"})


class AggregateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(..., min_length=1, max_length=128)
    collection: str = Field(..., min_length=1, max_length=128)
    pipeline: list[dict[str, Any]] = Field(default_factory=list)
    limit: int | None = Field(default=None, ge=1)

    @field_validator("pipeline")
    @classmethod
    def _no_write_stages(
        cls, value: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        for index, stage in enumerate(value):
            for stage_name in stage:
                if stage_name in _FORBIDDEN_STAGES:
                    raise ValueError(
                        f"Aggregation stage {stage_name!r} at index {index} "
                        f"writes to the database; only read-only pipelines "
                        f"are allowed."
                    )
        return value


def _run(session: Session, args: AggregateInput) -> dict[str, Any]:
    coll = session.mongo[args.database][args.collection]

    pipeline = list(args.pipeline)

    effective_cap = session.max_documents_per_query
    if args.limit is not None:
        effective_cap = min(args.limit, session.max_documents_per_query)

    # Cap + 1 so collect_capped can tell whether more docs were available.
    pipeline.append({"$limit": effective_cap + 1})

    cursor = coll.aggregate(pipeline, maxTimeMS=session.max_time_ms)

    documents, truncated = collect_capped(
        cursor,
        doc_cap=effective_cap,
        byte_cap=session.max_response_bytes,
    )

    return {
        "documents": documents,
        "count": len(documents),
        "truncated": truncated,
    }


aggregate = Tool(
    name="aggregate",
    operation_type="read",
    input_model=AggregateInput,
    fn=_run,
)
