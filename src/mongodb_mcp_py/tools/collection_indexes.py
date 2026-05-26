"""``collection-indexes`` — read-only metadata tool.

Returns ``collection.index_information()`` for a named collection. Output is
a plain dict; non-JSON-encodable values (``datetime``, ``ObjectId``) are
stringified by the untrusted-data wrapper's ``default=str`` fallback. Once
the Slice-2 bson Extended JSON encoder lands these round-trip more cleanly.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from mongodb_mcp_py.session import Session
from mongodb_mcp_py.tools._tool import Tool


class CollectionIndexesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(..., min_length=1, max_length=128)
    collection: str = Field(..., min_length=1, max_length=128)


def _run(session: Session, args: CollectionIndexesInput) -> dict[str, Any]:
    coll = session.mongo[args.database][args.collection]
    return dict(coll.index_information())


collection_indexes = Tool(
    name="collection-indexes",
    operation_type="metadata",
    input_model=CollectionIndexesInput,
    fn=_run,
)
