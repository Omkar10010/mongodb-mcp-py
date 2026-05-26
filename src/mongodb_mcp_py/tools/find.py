"""``find`` — read tool.

Runs ``coll.find(filter, projection)`` with cursor-level options for sort,
skip, limit, and ``maxTimeMS`` (AC-S05). The effective document cap is
``min(user_limit, session.max_documents_per_query)`` and the response is
additionally bounded by ``session.max_response_bytes`` (AC-S05). We request
``cap + 1`` from Mongo so the helper can detect overflow rather than rely
on Mongo silently truncating.

Returns ``{"documents": [...], "count": N, "truncated": bool}``. The
runner re-wraps the dict through ``wrap_untrusted_data``, which encodes
the BSON-typed values as Extended JSON v2 RELAXED (AC-F3).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._cursor import collect_capped
from mongodb_mcp_py.tools._tool import Tool


class FindInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(..., min_length=1, max_length=128)
    collection: str = Field(..., min_length=1, max_length=128)
    filter: dict[str, Any] = Field(default_factory=dict)
    projection: dict[str, Any] | None = Field(default=None)
    sort: dict[str, int] | None = Field(default=None)
    limit: int | None = Field(default=None, ge=1)
    skip: int | None = Field(default=None, ge=0)

    @field_validator("sort")
    @classmethod
    def _valid_sort_directions(
        cls, value: dict[str, int] | None,
    ) -> dict[str, int] | None:
        if value is None:
            return value
        for field_name, direction in value.items():
            if direction not in (1, -1):
                raise ValueError(
                    f"sort direction for {field_name!r} must be 1 or -1, "
                    f"got {direction!r}"
                )
        return value


def _run(session: Session, args: FindInput) -> dict[str, Any]:
    coll = session.mongo[args.database][args.collection]
    cursor = coll.find(args.filter, args.projection)

    if args.sort is not None:
        cursor = cursor.sort(list(args.sort.items()))
    if args.skip is not None:
        cursor = cursor.skip(args.skip)

    # AC-S05: maxTimeMS on the cursor.
    cursor = cursor.max_time_ms(session.max_time_ms)

    # Effective doc cap = min(user-requested, session cap).
    effective_cap = session.max_documents_per_query
    if args.limit is not None:
        effective_cap = min(args.limit, session.max_documents_per_query)

    # Request one more than the cap so collect_capped can detect overflow.
    cursor = cursor.limit(effective_cap + 1)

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


find = Tool(
    name="find",
    operation_type="read",
    input_model=FindInput,
    fn=_run,
)
