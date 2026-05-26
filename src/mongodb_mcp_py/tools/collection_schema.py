"""``collection-schema`` — read-only metadata tool.

MongoDB is schemaless, so "schema" means inferring per-field types from a
random sample of documents. Sampling uses ``$sample`` so the result is
representative of the whole collection rather than the first N docs, which
on many deployments are atypical (early seed data, deleted-and-reinserted
docs at the head of the index, etc.).

Capped by ``session.max_time_ms`` — a ``$sample`` on a huge collection can
be slow without it. Returns ``{sample_size, fields: {name: {types, count}}}``
where ``types`` is the set of Python type names observed for that field and
``count`` is the number of docs in the sample that contained the field.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._tool import Tool


class CollectionSchemaInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(..., min_length=1, max_length=128)
    collection: str = Field(..., min_length=1, max_length=128)
    sample_size: int = Field(default=100, ge=1, le=10_000)


def _run(session: Session, args: CollectionSchemaInput) -> dict[str, Any]:
    coll = session.mongo[args.database][args.collection]
    pipeline = [{"$sample": {"size": args.sample_size}}]
    cursor = coll.aggregate(pipeline, maxTimeMS=session.max_time_ms)

    fields: dict[str, dict[str, Any]] = {}
    sample_count = 0
    for doc in cursor:
        sample_count += 1
        for key, value in doc.items():
            entry = fields.setdefault(key, {"types": set(), "count": 0})
            entry["types"].add(type(value).__name__)
            entry["count"] += 1

    return {
        "sample_size": sample_count,
        "fields": {
            name: {"types": sorted(meta["types"]), "count": meta["count"]}
            for name, meta in fields.items()
        },
    }


collection_schema = Tool(
    name="collection-schema",
    operation_type="metadata",
    input_model=CollectionSchemaInput,
    fn=_run,
)
